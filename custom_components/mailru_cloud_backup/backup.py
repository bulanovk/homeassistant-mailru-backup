"""Mail.ru Cloud backup agent for Home Assistant."""

from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC
from email.utils import parsedate_to_datetime
from functools import wraps
import logging
from time import time
from typing import Any, Concatenate, NoReturn

from aiohttp import ClientTimeout
from aiowebdav2.exceptions import (
    AccessDeniedError,
    ConnectionExceptionError,
    NoConnectionError,
    NotEnoughSpaceError,
    RemoteResourceNotFoundError,
    ResponseErrorCodeError,
    UnauthorizedError,
    WebDavError,
)

from homeassistant.components.backup import (
    AgentBackup,
    BackupAgent,
    BackupAgentError,
    BackupNotFound,
    OnProgressCallback,
)
from homeassistant.components.backup.agent import BackupAgentUnreachableError
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.json import json_dumps
from homeassistant.util.async_ import gather_with_limited_concurrency
from homeassistant.util.json import JSON_DECODE_EXCEPTIONS, json_loads_object

from . import MailruConfigEntry
from .const import (
    BACKUP_TIMEOUT_SECONDS,
    CACHE_TTL,
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
    METADATA_DOWNLOAD_CONCURRENCY,
)
from .paths import join_filename, resolve_base_path
from .storage import FolderIsFileError, async_ensure_folder

try:
    from homeassistant.components.backup import suggested_filename
except ImportError:
    # Older HA versions expose it only in backup.util.
    from homeassistant.components.backup.util import suggested_filename

_LOGGER = logging.getLogger(__name__)


async def async_get_backup_agents(hass: HomeAssistant) -> list[BackupAgent]:
    """Return a list of backup agents."""
    entries: list[MailruConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return [MailruCloudBackupAgent(hass, entry) for entry in entries]


@callback
def async_register_backup_agents_listener(
    hass: HomeAssistant,
    *,
    listener: Callable[[], None],
    **kwargs: Any,
) -> Callable[[], None]:
    """Register a listener to be called when agents are added or removed.

    :return: A function to unregister the listener.
    """
    hass.data.setdefault(DATA_BACKUP_AGENT_LISTENERS, []).append(listener)

    @callback
    def remove_listener() -> None:
        """Remove the listener."""
        hass.data[DATA_BACKUP_AGENT_LISTENERS].remove(listener)
        if not hass.data[DATA_BACKUP_AGENT_LISTENERS]:
            del hass.data[DATA_BACKUP_AGENT_LISTENERS]

    return remove_listener


def suggested_filenames(backup: AgentBackup) -> tuple[str, str]:
    """Return the suggested filenames for the backup and metadata."""
    base_name = suggested_filename(backup).rsplit(".", 1)[0]
    return f"{base_name}.tar", f"{base_name}.metadata.json"


def _normalize_date(modified: str) -> str:
    """Normalize a server RFC1123 mtime to a parseable ISO 8601 datetime.

    HA's suggested_filename and age-based retention require an ISO datetime;
    a raw RFC1123 string (or empty) would raise. Unknown/invalid → epoch UTC.
    """
    try:
        parsed = parsedate_to_datetime(modified)
    except (TypeError, ValueError, IndexError, OverflowError):
        return "1970-01-01T00:00:00+00:00"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.isoformat()


def _raise_backup_error(
    entry: MailruConfigEntry, hass: HomeAssistant, err: Exception
) -> NoReturn:
    """Map an aiowebdav2/timeout error to an HA backup error and raise it."""
    if isinstance(err, (UnauthorizedError, AccessDeniedError)):
        entry.async_start_reauth(hass)
        raise BackupAgentError("Authentication failed. Please reconfigure.") from err
    if isinstance(err, NotEnoughSpaceError):
        raise BackupAgentError("Insufficient storage on Mail.ru Cloud.") from err
    if isinstance(err, ResponseErrorCodeError):
        if err.code == 413:
            raise BackupAgentError(
                "File too large for Mail.ru Cloud (free plan limit 2 GiB)."
            ) from err
        _LOGGER.debug("Full error: %s", err, exc_info=True)
        raise BackupAgentUnreachableError(str(err)) from err
    if isinstance(err, (ConnectionExceptionError, NoConnectionError, TimeoutError)):
        raise BackupAgentUnreachableError("Cannot connect to Mail.ru Cloud.") from err
    if isinstance(err, RemoteResourceNotFoundError):
        raise BackupNotFound("Backup not found on Mail.ru Cloud") from err
    _LOGGER.debug("Full error: %s", err, exc_info=True)
    raise BackupAgentUnreachableError(str(err)) from err


def handle_backup_errors[_R, **P](
    func: Callable[Concatenate["MailruCloudBackupAgent", P], Coroutine[Any, Any, _R]],
) -> Callable[Concatenate["MailruCloudBackupAgent", P], Coroutine[Any, Any, _R]]:
    """Map aiowebdav2 errors to HA backup agent errors."""

    @wraps(func)
    async def wrapper(
        self: "MailruCloudBackupAgent", *args: P.args, **kwargs: P.kwargs
    ) -> _R:
        try:
            return await func(self, *args, **kwargs)
        except (WebDavError, TimeoutError) as err:
            _raise_backup_error(self._entry, self._hass, err)

    return wrapper


class MailruCloudBackupAgent(BackupAgent):
    """Mail.ru Cloud backup agent."""

    domain = DOMAIN
    name = "Mail.ru Cloud"

    def __init__(self, hass: HomeAssistant, entry: MailruConfigEntry) -> None:
        """Initialize the backup agent."""
        super().__init__()
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data
        # Stable across reconfigure (email/folder change): HA stores automatic
        # backup settings per agent_id, so it must not depend on config data.
        # Matches core webdav (entry.entry_id), not the email/folder unique_id.
        self.unique_id = entry.entry_id
        self._backup_path = resolve_base_path(entry.data)
        self._cache_metadata_files: dict[str, AgentBackup] = {}
        self._cache_tar_paths: dict[str, str] = {}
        self._cache_expiration = time()

    @handle_backup_errors
    async def async_download_backup(
        self, backup_id: str, **kwargs: Any
    ) -> AsyncIterator[bytes]:
        """Download a backup file.

        Errors resolving the backup surface before the stream starts.
        """
        await self._find_backup_by_id(backup_id)
        # Use the actual listing path: recomputing suggested_filename would
        # break fallback backups and names the server may have normalized.
        tar_path = self._cache_tar_paths[backup_id]
        return self._wrap_stream(
            await self._client.download_iter(
                tar_path,
                timeout=ClientTimeout(total=BACKUP_TIMEOUT_SECONDS),
            )
        )

    async def _wrap_stream(
        self, iterator: AsyncIterator[bytes]
    ) -> AsyncIterator[bytes]:
        """Translate failures that occur while consuming the download stream.

        The decorator only covers acquiring the iterator; connection/auth
        errors raised mid-stream must be mapped too, not escape raw.
        """
        try:
            async for chunk in iterator:
                yield chunk
        except (WebDavError, TimeoutError) as err:
            _raise_backup_error(self._entry, self._hass, err)

    @handle_backup_errors
    async def async_upload_backup(
        self,
        *,
        open_stream: Callable[[], Coroutine[Any, Any, AsyncIterator[bytes]]],
        backup: AgentBackup,
        on_progress: OnProgressCallback,
        **kwargs: Any,
    ) -> None:
        """Upload a backup and its metadata sidecar."""
        filename_tar, filename_meta = suggested_filenames(backup)
        tar_path = join_filename(self._backup_path, filename_tar)
        meta_path = join_filename(self._backup_path, filename_meta)

        try:
            await async_ensure_folder(self._client, self._backup_path)
        except FolderIsFileError as err:
            raise BackupAgentError("Backup folder path is occupied by a file") from err

        # Preflight quota when the server reports it; skip otherwise.
        try:
            quota = await self._client.quota()
        except (WebDavError, TimeoutError):
            quota = None
        if (
            quota is not None
            and quota.available_bytes is not None
            and quota.available_bytes < backup.size
        ):
            free_gb = quota.available_bytes / (1024**3)
            needed_gb = backup.size / (1024**3)
            raise BackupAgentError(
                f"Insufficient storage on Mail.ru Cloud: "
                f"{free_gb:.2f} GB free, {needed_gb:.2f} GB needed"
            )

        # Invalidate any previous completion record BEFORE replacing the
        # archive. If the new sidecar PUT then fails, no stale sidecar must
        # remain authoritative for the replacement tar (which would list one
        # backup's metadata while downloading another's contents). A non-404
        # failure here aborts the upload, leaving the old pair consistent.
        try:
            await self._client.clean(meta_path)
        except RemoteResourceNotFoundError:
            pass

        await self._client.upload_iter(
            await open_stream(),
            tar_path,
            timeout=ClientTimeout(total=BACKUP_TIMEOUT_SECONDS),
            content_length=backup.size,
            progress=lambda current, total: on_progress(bytes_uploaded=current),
        )
        await self._client.upload_iter(json_dumps(backup.as_dict()), meta_path)

        # Verification is best-effort: a mismatch is a warning, not a failure.
        try:
            info = await self._client.info(tar_path)
            remote_size = int(info.get("size") or 0)
        except (WebDavError, TimeoutError, ValueError) as err:
            # repr, not str: TimeoutError() has an empty message.
            _LOGGER.warning("Upload verification failed for %s: %r", tar_path, err)
        else:
            if remote_size != backup.size:
                _LOGGER.warning(
                    "Upload size mismatch for %s: expected %d, got %d",
                    tar_path,
                    backup.size,
                    remote_size,
                )

        # Reset the listing cache so the new backup shows up immediately.
        self._cache_expiration = time()

    @handle_backup_errors
    async def async_delete_backup(self, backup_id: str, **kwargs: Any) -> None:
        """Delete a backup file and its metadata sidecar."""
        await self._find_backup_by_id(backup_id)
        tar_path = self._cache_tar_paths[backup_id]
        meta_path = tar_path.rsplit(".", 1)[0] + ".metadata.json"

        try:
            await self._client.clean(tar_path)
        except RemoteResourceNotFoundError:
            _LOGGER.debug("Backup already deleted: %s", tar_path)

        try:
            await self._client.clean(meta_path)
        except RemoteResourceNotFoundError:
            _LOGGER.debug("Metadata already deleted: %s", meta_path)
        except WebDavError as err:
            _LOGGER.warning("Failed to delete metadata file %s: %s", meta_path, err)

        # Reset the listing cache so the deleted backup disappears immediately.
        self._cache_expiration = time()

    @handle_backup_errors
    async def async_list_backups(self, **kwargs: Any) -> list[AgentBackup]:
        """List backups."""
        return list((await self._list_cached_metadata_files()).values())

    async def _list_cached_metadata_files(self) -> dict[str, AgentBackup]:
        """List metadata files with a cache."""
        if time() <= self._cache_expiration:
            return self._cache_metadata_files

        try:
            files = await self._client.list_files(self._backup_path)
        except RemoteResourceNotFoundError:
            await async_ensure_folder(self._client, self._backup_path)
            self._cache_metadata_files = {}
            self._cache_tar_paths = {}
            self._cache_expiration = time() + CACHE_TTL
            return self._cache_metadata_files

        files_set = set(files)

        async def _download_metadata(path: str) -> AgentBackup | None:
            """Download and parse one metadata sidecar."""
            try:
                iterator = await self._client.download_iter(path)
                metadata_bytes = bytearray()
                async for chunk in iterator:
                    metadata_bytes.extend(chunk)
            except RemoteResourceNotFoundError:
                # Removed between PROPFIND and GET (e.g. a concurrent delete):
                # skip this file, do not abort the whole listing.
                _LOGGER.debug("Metadata file disappeared: %s", path)
                return None
            try:
                meta = AgentBackup.from_dict(json_loads_object(metadata_bytes))
                # from_dict does not validate scalar types; an unhashable or
                # empty backup_id would crash dict insertion below.
                if not isinstance(meta.backup_id, str) or not meta.backup_id:
                    raise ValueError("metadata has no valid backup_id")
            except (*JSON_DECODE_EXCEPTIONS, KeyError, TypeError, ValueError) as err:
                _LOGGER.warning(
                    "Skipping invalid backup metadata file %s: %s", path, err
                )
                return None
            return meta

        sidecar_paths = [f for f in files if f.endswith(".metadata.json")]
        parsed = await gather_with_limited_concurrency(
            METADATA_DOWNLOAD_CONCURRENCY,
            *(_download_metadata(p) for p in sidecar_paths),
        )
        result: dict[str, AgentBackup] = {}
        tar_map: dict[str, str] = {}
        ok_sidecars: set[str] = set()
        for path, meta in zip(sidecar_paths, parsed, strict=True):
            if meta is None:
                continue
            tar_path = path[: -len(".metadata.json")] + ".tar"
            # An orphaned sidecar (its archive is gone) must not advertise a
            # backup that can no longer be downloaded.
            if tar_path not in files_set:
                _LOGGER.debug("Skipping orphaned metadata file %s", path)
                continue
            result[meta.backup_id] = meta
            tar_map[meta.backup_id] = tar_path
            ok_sidecars.add(path)

        async def _fallback_from_tar(path: str) -> AgentBackup | None:
            """Build a minimal AgentBackup for a tar without usable sidecar."""
            sidecar = path.rsplit(".", 1)[0] + ".metadata.json"
            if sidecar in ok_sidecars:
                return None
            try:
                info = await self._client.info(path)
            except RemoteResourceNotFoundError:
                _LOGGER.debug("Backup file disappeared: %s", path)
                return None
            name = path.rsplit("/", 1)[-1]
            try:
                size = int(info.get("size") or 0)
            except ValueError:
                size = 0
            return AgentBackup(
                backup_id=name.rsplit(".", 1)[0],
                name=name,
                size=size,
                date=_normalize_date(info.get("modified") or ""),
                addons=[],
                database_included=False,
                extra_metadata={},
                folders=[],
                homeassistant_included=True,
                homeassistant_version=None,
                protected=False,
            )

        # Only .tar archives are supported, matching core webdav and HA's own
        # suggested_filename output (.tar.gz produced inconsistent stem pairs).
        tar_paths = [f for f in files if f.endswith(".tar")]
        fallbacks = await gather_with_limited_concurrency(
            METADATA_DOWNLOAD_CONCURRENCY,
            *(_fallback_from_tar(p) for p in tar_paths),
        )
        for path, fb in zip(tar_paths, fallbacks, strict=True):
            if fb is not None:
                result[fb.backup_id] = fb
                tar_map[fb.backup_id] = path

        self._cache_metadata_files = result
        self._cache_tar_paths = tar_map
        self._cache_expiration = time() + CACHE_TTL
        return self._cache_metadata_files

    async def _find_backup_by_id(self, backup_id: str) -> AgentBackup:
        """Find a backup by its backup ID on remote."""
        metadata_files = await self._list_cached_metadata_files()
        if metadata_file := metadata_files.get(backup_id):
            return metadata_file
        raise BackupNotFound(f"Backup {backup_id} not found")

    @handle_backup_errors
    async def async_get_backup(self, backup_id: str, **kwargs: Any) -> AgentBackup:
        """Return a backup."""
        return await self._find_backup_by_id(backup_id)
