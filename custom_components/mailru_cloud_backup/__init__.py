"""The Mail.ru Cloud backup integration."""

import logging

from aiowebdav2.client import Client
from aiowebdav2.exceptions import (
    AccessDeniedError,
    ConnectionExceptionError,
    NoConnectionError,
    UnauthorizedError,
    WebDavError,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .const import CONF_APP_PASSWORD, CONF_EMAIL, DATA_BACKUP_AGENT_LISTENERS
from .paths import resolve_base_path
from .storage import FolderIsFileError, async_ensure_folder
from .webdav_client import async_create_client

type MailruConfigEntry = ConfigEntry[Client]

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: MailruConfigEntry) -> bool:
    """Set up Mail.ru Cloud backup from a config entry."""
    client = async_create_client(
        hass, entry.data[CONF_EMAIL], entry.data[CONF_APP_PASSWORD]
    )
    base_path = resolve_base_path(entry.data)
    try:
        await async_ensure_folder(client, base_path)
    except (UnauthorizedError, AccessDeniedError) as err:
        raise ConfigEntryAuthFailed("Mail.ru Cloud authentication failed") from err
    except (ConnectionExceptionError, NoConnectionError, TimeoutError) as err:
        raise ConfigEntryNotReady("Cannot connect to Mail.ru Cloud") from err
    except FolderIsFileError as err:
        raise ConfigEntryNotReady(
            f"Backup path is occupied by a file: {err.path}"
        ) from err
    except WebDavError as err:
        # Transient HTTP failures (429/5xx etc.) must retry, not abort setup.
        raise ConfigEntryNotReady("Cannot connect to Mail.ru Cloud") from err

    entry.runtime_data = client
    entry.async_on_unload(
        entry.async_on_state_change(lambda: async_notify_backup_listeners(hass))
    )
    async_notify_backup_listeners(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MailruConfigEntry) -> bool:
    """Unload a Mail.ru Cloud backup config entry."""
    # runtime_data keeps its typed value (core convention): HA reads it only
    # for loaded entries and setup overwrites it on reload. The client borrows
    # the shared HA aiohttp session, which must not be closed here.
    async_notify_backup_listeners(hass)
    return True


@callback
def async_notify_backup_listeners(hass: HomeAssistant) -> None:
    """Notify all registered backup agent listeners."""
    for listener in hass.data.get(DATA_BACKUP_AGENT_LISTENERS, []):
        listener()
