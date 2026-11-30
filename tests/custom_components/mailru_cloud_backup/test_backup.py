"""Tests for the Mail.ru Cloud backup agent."""

import json
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
from aiohttp import ClientTimeout
from aiowebdav2.exceptions import (
    AccessDeniedError,
    ConnectionExceptionError,
    MethodNotSupportedError,
    NoConnectionError,
    NotEnoughSpaceError,
    RemoteResourceNotFoundError,
    ResponseErrorCodeError,
    UnauthorizedError,
)
from aiowebdav2.models import QuotaInfo
from homeassistant.components.backup import (
    AgentBackup,
    BackupAgentError,
    BackupNotFound,
)
from homeassistant.components.backup.agent import BackupAgentUnreachableError
from homeassistant.helpers.json import json_dumps

from custom_components import mailru_cloud_backup as init
from custom_components.mailru_cloud_backup import backup as backup_mod
from custom_components.mailru_cloud_backup.backup import (
    MailruCloudBackupAgent,
    async_get_backup_agents,
    async_register_backup_agents_listener,
    suggested_filenames,
)
from custom_components.mailru_cloud_backup.const import (
    DATA_BACKUP_AGENT_LISTENERS,
    DOMAIN,
)

BASE = "/Home Assistant Backups/Home"


def make_backup(backup_id="abc123", name="Home", size=1024):
    """Build an AgentBackup with valid defaults."""
    return AgentBackup(
        addons=[],
        backup_id=backup_id,
        date="2026-11-30T05:00:00+00:00",
        database_included=True,
        extra_metadata={},
        folders=[],
        homeassistant_included=True,
        homeassistant_version="2026.11.0",
        name=name,
        protected=False,
        size=size,
    )


def set_downloads(mock_client, contents):
    """Make download_iter yield per-path bytes."""

    async def _download_iter(remote_path, *, timeout=None):
        async def _gen():
            yield contents[remote_path]

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)


@pytest.fixture
def agent(hass, mock_config_entry, mock_client):
    mock_config_entry.runtime_data = mock_client
    return MailruCloudBackupAgent(hass, mock_config_entry)


async def test_get_backup_agents(hass, mock_config_entry, mock_client):
    mock_config_entry.runtime_data = mock_client
    hass.config_entries.async_loaded_entries = Mock(return_value=[mock_config_entry])
    agents = await async_get_backup_agents(hass)
    hass.config_entries.async_loaded_entries.assert_called_once_with(DOMAIN)
    assert len(agents) == 1
    assert isinstance(agents[0], MailruCloudBackupAgent)
    assert agents[0].domain == DOMAIN
    assert agents[0].name == "Mail.ru Cloud"


def test_listener_lifecycle(hass):
    listener = Mock()
    remove = async_register_backup_agents_listener(hass, listener=listener)
    assert hass.data[DATA_BACKUP_AGENT_LISTENERS] == [listener]
    init.async_notify_backup_listeners(hass)
    listener.assert_called_once()
    remove()
    assert DATA_BACKUP_AGENT_LISTENERS not in hass.data


def test_suggested_filenames():
    tar, meta = suggested_filenames(make_backup())
    assert tar == "Home_2026-11-30_05.00_00000000.tar"
    assert meta == "Home_2026-11-30_05.00_00000000.metadata.json"


async def test_list_from_sidecars(agent, mock_client):
    b1, b2 = make_backup("id-1"), make_backup("id-2", name="Other")
    set_downloads(
        mock_client,
        {
            f"{BASE}/a.metadata.json": json.dumps(b1.as_dict()).encode(),
            f"{BASE}/b.metadata.json": json.dumps(b2.as_dict()).encode(),
        },
    )
    mock_client.list_files.return_value = [
        f"{BASE}/a.tar",
        f"{BASE}/b.tar",
        f"{BASE}/a.metadata.json",
        f"{BASE}/b.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert {b.backup_id for b in result} == {"id-1", "id-2"}
    assert all(isinstance(b, AgentBackup) for b in result)


async def test_list_cache(agent, mock_client):
    mock_client.list_files.return_value = []
    await agent.async_list_backups()
    await agent.async_list_backups()
    mock_client.list_files.assert_awaited_once()


async def test_list_corrupt_sidecar_skipped(agent, mock_client, caplog):
    b1 = make_backup("id-1")
    set_downloads(
        mock_client,
        {
            f"{BASE}/a.metadata.json": json.dumps(b1.as_dict()).encode(),
            f"{BASE}/bad.metadata.json": b"{not json",
        },
    )
    mock_client.list_files.return_value = [
        f"{BASE}/a.tar",
        f"{BASE}/a.metadata.json",
        f"{BASE}/bad.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert [b.backup_id for b in result] == ["id-1"]
    assert "bad.metadata.json" in caplog.text


async def test_list_5000_sidecars(agent, mock_client):
    contents = {}
    names = []
    for i in range(5000):
        path = f"{BASE}/b{i}.metadata.json"
        names.append(f"{BASE}/b{i}.tar")
        names.append(path)
        contents[path] = json.dumps(make_backup(f"id-{i}").as_dict()).encode()
    set_downloads(mock_client, contents)
    mock_client.list_files.return_value = names
    result = await agent.async_list_backups()
    assert len(result) == 5000
    assert {b.backup_id for b in result} == {f"id-{i}" for i in range(5000)}


async def test_list_case_differing_not_deduped(agent, mock_client):
    set_downloads(
        mock_client,
        {
            f"{BASE}/A.metadata.json": json.dumps(
                make_backup("id-A").as_dict()
            ).encode(),
            f"{BASE}/a.metadata.json": json.dumps(
                make_backup("id-a").as_dict()
            ).encode(),
        },
    )
    mock_client.list_files.return_value = [
        f"{BASE}/A.tar",
        f"{BASE}/a.tar",
        f"{BASE}/A.metadata.json",
        f"{BASE}/a.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert {b.backup_id for b in result} == {"id-A", "id-a"}


async def test_list_missing_folder_creates(agent, mock_client):
    mock_client.list_files.side_effect = RemoteResourceNotFoundError(BASE)
    with patch.object(backup_mod, "async_ensure_folder", AsyncMock()) as ensure:
        result = await agent.async_list_backups()
    assert result == []
    ensure.assert_awaited_once_with(mock_client, BASE)


async def test_fallback_tar_without_sidecar(agent, mock_client):
    mock_client.list_files.return_value = [f"{BASE}/legacy.tar"]
    mock_client.info.return_value = {
        "created": "2026-11-29T10:00:00Z",
        "name": "legacy.tar",
        "size": "2048",
        "modified": "Sun, 30 Nov 2026 05:00:00 GMT",
        "etag": "x",
        "content_type": "application/x-tar",
    }
    result = await agent.async_list_backups()
    assert len(result) == 1
    fb = result[0]
    assert fb.backup_id == "legacy"
    assert fb.name == "legacy.tar"
    assert fb.size == 2048
    assert fb.protected is False
    # RFC1123 server mtime is normalized to ISO 8601 so HA's suggested_filename
    # and age-based retention can parse it.
    assert fb.date == "2026-11-30T05:00:00+00:00"
    mock_client.info.assert_awaited_once_with(f"{BASE}/legacy.tar")


async def test_fallback_tar_with_corrupt_sidecar(agent, mock_client):
    set_downloads(mock_client, {f"{BASE}/legacy.metadata.json": b"broken"})
    mock_client.list_files.return_value = [
        f"{BASE}/legacy.tar",
        f"{BASE}/legacy.metadata.json",
    ]
    mock_client.info.return_value = {
        "size": "10",
        "modified": "Sun, 30 Nov 2026 05:00:00 GMT",
        "name": "legacy.tar",
    }
    result = await agent.async_list_backups()
    assert len(result) == 1
    assert result[0].backup_id == "legacy"
    assert result[0].size == 10


async def test_no_duplicate_when_sidecar_valid(agent, mock_client):
    b1 = make_backup("id-1")
    stem = "Home_2026-11-30_05.00_00000000"
    set_downloads(
        mock_client,
        {f"{BASE}/{stem}.metadata.json": json.dumps(b1.as_dict()).encode()},
    )
    mock_client.list_files.return_value = [
        f"{BASE}/{stem}.tar",
        f"{BASE}/{stem}.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert len(result) == 1
    assert result[0].backup_id == "id-1"
    mock_client.info.assert_not_called()


async def test_get_backup_known(agent, mock_client):
    b1 = make_backup("id-1")
    set_downloads(
        mock_client, {f"{BASE}/a.metadata.json": json.dumps(b1.as_dict()).encode()}
    )
    mock_client.list_files.return_value = [f"{BASE}/a.tar", f"{BASE}/a.metadata.json"]
    assert await agent.async_get_backup("id-1") == b1


async def test_get_backup_unknown(agent, mock_client):
    mock_client.list_files.return_value = []
    with pytest.raises(BackupNotFound):
        await agent.async_get_backup("nope")


def make_open_stream():
    """open_stream callable returning an async iterator of bytes."""

    async def _open():
        async def _gen():
            yield b"payload"

        return _gen()

    return AsyncMock(side_effect=_open)


async def test_upload_success(agent, mock_client):
    backup = make_backup(size=1024)
    mock_client.info.return_value = {"size": "1024"}
    open_stream = make_open_stream()
    on_progress = Mock()
    with patch.object(backup_mod, "async_ensure_folder", AsyncMock()) as ensure:
        await agent.async_upload_backup(
            open_stream=open_stream, backup=backup, on_progress=on_progress
        )
    ensure.assert_awaited_once_with(mock_client, BASE)
    open_stream.assert_awaited_once()
    assert mock_client.upload_iter.await_count == 2
    tar_call = mock_client.upload_iter.await_args_list[0]
    assert tar_call.args[1] == f"{BASE}/Home_2026-11-30_05.00_00000000.tar"
    assert tar_call.kwargs["content_length"] == 1024
    assert tar_call.kwargs["timeout"] == ClientTimeout(total=12 * 3600)
    meta_call = mock_client.upload_iter.await_args_list[1]
    assert meta_call.args[1] == f"{BASE}/Home_2026-11-30_05.00_00000000.metadata.json"
    assert meta_call.args[0] == json_dumps(backup.as_dict())
    # Progress callback bridges aiowebdav2 (current, total) to HA keyword API.
    tar_call.kwargs["progress"](512, 1024)
    on_progress.assert_called_once_with(bytes_uploaded=512)
    # Mail.ru returns 501 for PROPPATCH and has no LOCK: never call them.
    mock_client.set_property.assert_not_called()
    mock_client.lock.assert_not_called()


async def test_upload_invalidates_cache(agent, mock_client):
    mock_client.list_files.return_value = []
    mock_client.info.return_value = {"size": "1024"}
    await agent.async_list_backups()
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    await agent.async_list_backups()
    assert mock_client.list_files.await_count == 2


async def test_upload_quota_insufficient(agent, mock_client):
    mock_client.quota.return_value = QuotaInfo(available_bytes=100, used_bytes=0)
    with pytest.raises(BackupAgentError) as exc:
        await agent.async_upload_backup(
            open_stream=make_open_stream(),
            backup=make_backup(size=2 * 1024**3),
            on_progress=Mock(),
        )
    assert "GB" in str(exc.value)
    mock_client.upload_iter.assert_not_called()


async def test_upload_quota_none_skips_preflight(agent, mock_client):
    mock_client.quota.return_value = QuotaInfo(available_bytes=None, used_bytes=None)
    mock_client.info.return_value = {"size": "1024"}
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    assert mock_client.upload_iter.await_count == 2


async def test_upload_quota_error_skips_preflight(agent, mock_client):
    mock_client.quota.side_effect = MethodNotSupportedError(
        name="quota", server="webdav.cloud.mail.ru"
    )
    mock_client.info.return_value = {"size": "1024"}
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    assert mock_client.upload_iter.await_count == 2


async def test_upload_folder_is_file(agent, mock_client):
    mock_client.is_dir.return_value = False
    with pytest.raises(BackupAgentError):
        await agent.async_upload_backup(
            open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
        )
    mock_client.upload_iter.assert_not_called()


async def test_upload_size_mismatch_warning(agent, mock_client, caplog):
    mock_client.info.return_value = {"size": "999"}
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    assert "mismatch" in caplog.text.lower()


async def test_upload_verification_timeout_logs_exception_type(
    agent, mock_client, caplog
):
    # TimeoutError has an empty str(); the warning must still say what failed.
    mock_client.info.side_effect = TimeoutError()
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    assert mock_client.upload_iter.await_count == 2
    assert "TimeoutError" in caplog.text


@pytest.mark.parametrize("err", [UnauthorizedError("u"), AccessDeniedError("u")])
async def test_upload_auth_error(agent, mock_client, mock_config_entry, hass, err):
    mock_client.upload_iter.side_effect = err
    with pytest.raises(BackupAgentError):
        await agent.async_upload_backup(
            open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
        )
    mock_config_entry.async_start_reauth.assert_called_once_with(hass)


@pytest.mark.parametrize(
    ("err", "expected"),
    [
        (NotEnoughSpaceError(), BackupAgentError),
        (ConnectionExceptionError(OSError("x")), BackupAgentUnreachableError),
        (NoConnectionError("host"), BackupAgentUnreachableError),
        (TimeoutError(), BackupAgentUnreachableError),
        (
            ResponseErrorCodeError(url="u", code=500, message="m"),
            BackupAgentUnreachableError,
        ),
    ],
)
async def test_upload_error_mapping(agent, mock_client, err, expected):
    mock_client.upload_iter.side_effect = err
    with pytest.raises(expected) as exc:
        await agent.async_upload_backup(
            open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
        )
    assert type(exc.value) is expected


async def test_upload_413(agent, mock_client):
    mock_client.upload_iter.side_effect = ResponseErrorCodeError(
        url="u", code=413, message="too large"
    )
    with pytest.raises(BackupAgentError) as exc:
        await agent.async_upload_backup(
            open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
        )
    assert type(exc.value) is BackupAgentError
    assert "2 GiB" in str(exc.value)


STEM = "Home_2026-11-30_05.00_00000000"


def setup_sidecar(mock_client, backup, stem=STEM):
    """Listing with one valid sidecar AND its tar; download_iter serves it."""
    set_downloads(
        mock_client,
        {f"{BASE}/{stem}.metadata.json": json.dumps(backup.as_dict()).encode()},
    )
    mock_client.list_files.return_value = [
        f"{BASE}/{stem}.tar",
        f"{BASE}/{stem}.metadata.json",
    ]


async def test_download_resolves_and_streams(agent, mock_client, download_chunks):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"
    tar_path = f"{BASE}/{STEM}.tar"

    async def _download_iter(remote_path, *, timeout=None):
        async def _gen():
            if remote_path == sidecar_path:
                yield json.dumps(b1.as_dict()).encode()
            else:
                for chunk in download_chunks:
                    yield chunk

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [tar_path, sidecar_path]

    stream = await agent.async_download_backup("id-1")
    assert [chunk async for chunk in stream] == download_chunks
    tar_call = mock_client.download_iter.await_args_list[-1]
    assert tar_call.args[0] == tar_path
    assert tar_call.kwargs["timeout"] == ClientTimeout(total=12 * 3600)


async def test_download_unknown_id(agent, mock_client):
    mock_client.list_files.return_value = []
    with pytest.raises(BackupNotFound):
        await agent.async_download_backup("nope")
    mock_client.download_iter.assert_not_called()


async def test_download_fallback_uses_listing_path(agent, mock_client, download_chunks):
    mock_client.list_files.return_value = [f"{BASE}/legacy.tar"]
    mock_client.info.return_value = {
        "size": "2048",
        "modified": "Sun, 30 Nov 2026 05:00:00 GMT",
        "name": "legacy.tar",
    }

    async def _download_iter(remote_path, *, timeout=None):
        async def _gen():
            for chunk in download_chunks:
                yield chunk

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    stream = await agent.async_download_backup("legacy")
    assert [chunk async for chunk in stream] == download_chunks
    assert mock_client.download_iter.await_args.args[0] == f"{BASE}/legacy.tar"


@pytest.mark.parametrize("err", [UnauthorizedError("u"), AccessDeniedError("u")])
async def test_download_auth_error(agent, mock_client, mock_config_entry, hass, err):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path.endswith(".tar"):
            raise err

        async def _gen():
            yield json.dumps(b1.as_dict()).encode()

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [f"{BASE}/{STEM}.tar", sidecar_path]
    with pytest.raises(BackupAgentError):
        await agent.async_download_backup("id-1")
    mock_config_entry.async_start_reauth.assert_called_once_with(hass)


async def test_download_network_error(agent, mock_client):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path.endswith(".tar"):
            raise ConnectionExceptionError(OSError("x"))

        async def _gen():
            yield json.dumps(b1.as_dict()).encode()

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [f"{BASE}/{STEM}.tar", sidecar_path]
    with pytest.raises(BackupAgentUnreachableError):
        await agent.async_download_backup("id-1")


async def test_download_tar_404(agent, mock_client):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path.endswith(".tar"):
            raise RemoteResourceNotFoundError(remote_path)

        async def _gen():
            yield json.dumps(b1.as_dict()).encode()

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [f"{BASE}/{STEM}.tar", sidecar_path]
    with pytest.raises(BackupNotFound):
        await agent.async_download_backup("id-1")


async def test_delete_cleans_tar_and_sidecar(agent, mock_client):
    setup_sidecar(mock_client, make_backup("id-1"))
    await agent.async_delete_backup("id-1")
    assert mock_client.clean.await_args_list == [
        call(f"{BASE}/{STEM}.tar"),
        call(f"{BASE}/{STEM}.metadata.json"),
    ]


async def test_delete_invalidates_cache(agent, mock_client):
    setup_sidecar(mock_client, make_backup("id-1"))
    await agent.async_list_backups()
    await agent.async_delete_backup("id-1")
    await agent.async_list_backups()
    assert mock_client.list_files.await_count == 2


async def test_delete_tar_404_idempotent(agent, mock_client):
    setup_sidecar(mock_client, make_backup("id-1"))
    mock_client.clean.side_effect = [
        RemoteResourceNotFoundError(f"{BASE}/{STEM}.tar"),
        None,
    ]
    await agent.async_delete_backup("id-1")
    assert mock_client.clean.await_count == 2


async def test_delete_sidecar_error_warning(agent, mock_client, caplog):
    setup_sidecar(mock_client, make_backup("id-1"))
    mock_client.clean.side_effect = [
        None,
        ResponseErrorCodeError(url="u", code=500, message="m"),
    ]
    await agent.async_delete_backup("id-1")
    assert "metadata" in caplog.text.lower()


async def test_delete_unknown_id(agent, mock_client):
    mock_client.list_files.return_value = []
    with pytest.raises(BackupNotFound):
        await agent.async_delete_backup("nope")
    mock_client.clean.assert_not_called()


async def test_delete_auth_error(agent, mock_client, mock_config_entry, hass):
    setup_sidecar(mock_client, make_backup("id-1"))
    mock_client.clean.side_effect = UnauthorizedError("u")
    with pytest.raises(BackupAgentError):
        await agent.async_delete_backup("id-1")
    mock_config_entry.async_start_reauth.assert_called_once_with(hass)


async def test_delete_network_error(agent, mock_client):
    setup_sidecar(mock_client, make_backup("id-1"))
    mock_client.clean.side_effect = NoConnectionError("host")
    with pytest.raises(BackupAgentUnreachableError):
        await agent.async_delete_backup("id-1")


async def test_list_auth_error(agent, mock_client, mock_config_entry, hass):
    mock_client.list_files.side_effect = UnauthorizedError("u")
    with pytest.raises(BackupAgentError):
        await agent.async_list_backups()
    mock_config_entry.async_start_reauth.assert_called_once_with(hass)


# --- Final-review regressions ---


def test_agent_unique_id_stable_entry_id(hass, mock_config_entry, mock_client):
    """Agent identity must survive reconfigure (email/folder change)."""
    mock_config_entry.runtime_data = mock_client
    mock_config_entry.unique_id = "user@mail.ru:home"
    mock_config_entry.entry_id = "stable_entry_id"
    agent = MailruCloudBackupAgent(hass, mock_config_entry)
    assert agent.unique_id == "stable_entry_id"


async def test_fallback_date_missing_is_parseable(agent, mock_client):
    from homeassistant.util import dt as dt_util

    mock_client.list_files.return_value = [f"{BASE}/legacy.tar"]
    mock_client.info.return_value = {"size": "10", "modified": "", "name": "legacy.tar"}
    fb = (await agent.async_list_backups())[0]
    assert dt_util.parse_datetime(fb.date) is not None
    backup_mod.suggested_filename(fb)  # must not raise


async def test_fallback_date_invalid_is_parseable(agent, mock_client):
    from homeassistant.util import dt as dt_util

    mock_client.list_files.return_value = [f"{BASE}/legacy.tar"]
    mock_client.info.return_value = {
        "size": "10",
        "modified": "not-a-date",
        "name": "legacy.tar",
    }
    fb = (await agent.async_list_backups())[0]
    assert dt_util.parse_datetime(fb.date) is not None
    backup_mod.suggested_filename(fb)


async def test_list_orphan_sidecar_excluded(agent, mock_client):
    """A sidecar whose tar is absent from the listing must not be advertised."""
    b1 = make_backup("id-1")
    set_downloads(
        mock_client, {f"{BASE}/a.metadata.json": json.dumps(b1.as_dict()).encode()}
    )
    mock_client.list_files.return_value = [f"{BASE}/a.metadata.json"]
    assert await agent.async_list_backups() == []


async def test_list_malformed_backup_id_skipped(agent, mock_client, caplog):
    good = make_backup("id-1")
    bad = good.as_dict()
    bad["backup_id"] = []  # syntactically valid JSON, semantically malformed
    set_downloads(
        mock_client,
        {
            f"{BASE}/a.metadata.json": json.dumps(good.as_dict()).encode(),
            f"{BASE}/bad.metadata.json": json.dumps(bad).encode(),
        },
    )
    mock_client.list_files.return_value = [
        f"{BASE}/a.tar",
        f"{BASE}/a.metadata.json",
        f"{BASE}/bad.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert [b.backup_id for b in result] == ["id-1"]
    assert "bad.metadata.json" in caplog.text


async def test_list_sidecar_disappears_mid_listing(agent, mock_client):
    b1 = make_backup("id-1")

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path.endswith("gone.metadata.json"):
            raise RemoteResourceNotFoundError(remote_path)

        async def _gen():
            yield json.dumps(b1.as_dict()).encode()

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [
        f"{BASE}/a.tar",
        f"{BASE}/a.metadata.json",
        f"{BASE}/gone.metadata.json",
    ]
    result = await agent.async_list_backups()
    assert [b.backup_id for b in result] == ["id-1"]


async def test_list_fallback_tar_disappears(agent, mock_client):
    mock_client.list_files.return_value = [f"{BASE}/a.tar", f"{BASE}/gone.tar"]

    async def _info(path):
        if path.endswith("gone.tar"):
            raise RemoteResourceNotFoundError(path)
        return {
            "size": "10",
            "modified": "Sun, 30 Nov 2026 05:00:00 GMT",
            "name": "a.tar",
        }

    mock_client.info = AsyncMock(side_effect=_info)
    result = await agent.async_list_backups()
    assert [b.backup_id for b in result] == ["a"]


async def test_list_ignores_tar_gz(agent, mock_client):
    """Only .tar archives are supported (matches core webdav)."""
    mock_client.list_files.return_value = [f"{BASE}/arch.tar.gz"]
    mock_client.info.return_value = {
        "size": "10",
        "modified": "",
        "name": "arch.tar.gz",
    }
    assert await agent.async_list_backups() == []


async def test_download_stream_consumption_error(agent, mock_client):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"
    tar_path = f"{BASE}/{STEM}.tar"

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path == sidecar_path:

            async def _s():
                yield json.dumps(b1.as_dict()).encode()

            return _s()

        async def _gen():
            yield b"partial"
            raise ConnectionExceptionError(OSError("mid-stream"))

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [tar_path, sidecar_path]
    stream = await agent.async_download_backup("id-1")
    with pytest.raises(BackupAgentUnreachableError):
        [chunk async for chunk in stream]


async def test_download_stream_auth_error(agent, mock_client, mock_config_entry, hass):
    b1 = make_backup("id-1")
    sidecar_path = f"{BASE}/{STEM}.metadata.json"
    tar_path = f"{BASE}/{STEM}.tar"

    async def _download_iter(remote_path, *, timeout=None):
        if remote_path == sidecar_path:

            async def _s():
                yield json.dumps(b1.as_dict()).encode()

            return _s()

        async def _gen():
            yield b"partial"
            raise UnauthorizedError("u")

        return _gen()

    mock_client.download_iter = AsyncMock(side_effect=_download_iter)
    mock_client.list_files.return_value = [tar_path, sidecar_path]
    stream = await agent.async_download_backup("id-1")
    with pytest.raises(BackupAgentError):
        [chunk async for chunk in stream]
    mock_config_entry.async_start_reauth.assert_called_once_with(hass)


async def test_upload_overwrite_invalidates_old_sidecar(agent, mock_client):
    """Tar PUT ok but sidecar PUT fails must not leave stale metadata."""
    mock_client.info.return_value = {"size": "1024"}
    meta_path = f"{BASE}/Home_2026-11-30_05.00_00000000.metadata.json"
    mock_client.upload_iter.side_effect = [
        None,
        ConnectionExceptionError(OSError("sidecar failed")),
    ]
    with pytest.raises(BackupAgentUnreachableError):
        await agent.async_upload_backup(
            open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
        )
    # The previous completion record is removed before the archive is replaced.
    mock_client.clean.assert_awaited_once_with(meta_path)


async def test_upload_new_backup_sidecar_absent_ok(agent, mock_client):
    mock_client.clean.side_effect = RemoteResourceNotFoundError("meta")
    mock_client.info.return_value = {"size": "1024"}
    await agent.async_upload_backup(
        open_stream=make_open_stream(), backup=make_backup(), on_progress=Mock()
    )
    assert mock_client.upload_iter.await_count == 2
