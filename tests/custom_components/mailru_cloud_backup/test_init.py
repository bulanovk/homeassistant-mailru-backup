"""Tests for config entry setup/unload and agent listeners."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiowebdav2.exceptions import (
    AccessDeniedError,
    ConnectionExceptionError,
    NoConnectionError,
    ResponseErrorCodeError,
    UnauthorizedError,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from custom_components import mailru_cloud_backup as init
from custom_components.mailru_cloud_backup.const import DATA_BACKUP_AGENT_LISTENERS
from custom_components.mailru_cloud_backup.storage import FolderIsFileError


async def test_setup_entry_success(hass, mock_config_entry, mock_client):
    listener = Mock()
    hass.data[DATA_BACKUP_AGENT_LISTENERS] = [listener]
    with (
        patch.object(init, "async_create_client", return_value=mock_client) as create,
        patch.object(init, "async_ensure_folder", AsyncMock()) as ensure,
    ):
        assert await init.async_setup_entry(hass, mock_config_entry) is True

    create.assert_called_once_with(hass, "user@mail.ru", "test-app-password")
    ensure.assert_awaited_once_with(mock_client, "/Home Assistant Backups/Home")
    assert mock_config_entry.runtime_data is mock_client
    mock_config_entry.async_on_unload.assert_called_once()
    mock_config_entry.async_on_state_change.assert_called_once()
    listener.assert_called_once()

    # The registered state-change callback notifies listeners too.
    state_callback = mock_config_entry.async_on_state_change.call_args[0][0]
    listener.reset_mock()
    state_callback()
    listener.assert_called_once()


@pytest.mark.parametrize(
    "err",
    [UnauthorizedError("/"), AccessDeniedError("/")],
)
async def test_setup_entry_auth_failed(hass, mock_config_entry, mock_client, err):
    with (
        patch.object(init, "async_create_client", return_value=mock_client),
        patch.object(init, "async_ensure_folder", AsyncMock(side_effect=err)),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await init.async_setup_entry(hass, mock_config_entry)
    assert mock_config_entry.runtime_data is None


@pytest.mark.parametrize(
    "err",
    [
        ConnectionExceptionError(OSError("boom")),
        NoConnectionError("webdav.cloud.mail.ru"),
        TimeoutError(),
        FolderIsFileError("/Home Assistant Backups"),
    ],
)
async def test_setup_entry_not_ready(hass, mock_config_entry, mock_client, err):
    with (
        patch.object(init, "async_create_client", return_value=mock_client),
        patch.object(init, "async_ensure_folder", AsyncMock(side_effect=err)),
        pytest.raises(ConfigEntryNotReady),
    ):
        await init.async_setup_entry(hass, mock_config_entry)
    assert mock_config_entry.runtime_data is None


@pytest.mark.parametrize("code", [429, 500, 503])
async def test_setup_entry_transient_http_not_ready(
    hass, mock_config_entry, mock_client, code
):
    """Transient WebDAV HTTP failures must retry (ConfigEntryNotReady), not abort."""
    err = ResponseErrorCodeError(url="u", code=code, message="m")
    with (
        patch.object(init, "async_create_client", return_value=mock_client),
        patch.object(init, "async_ensure_folder", AsyncMock(side_effect=err)),
        pytest.raises(ConfigEntryNotReady),
    ):
        await init.async_setup_entry(hass, mock_config_entry)


async def test_unload_entry(hass, mock_config_entry, mock_client):
    mock_config_entry.runtime_data = mock_client
    listener = Mock()
    hass.data[DATA_BACKUP_AGENT_LISTENERS] = [listener]

    assert await init.async_unload_entry(hass, mock_config_entry) is True

    # Core convention: runtime_data stays typed (ConfigEntry[Client]); HA only
    # reads it for loaded entries, and setup overwrites it on reload.
    assert mock_config_entry.runtime_data is mock_client
    listener.assert_called_once()


def test_notify_listeners_empty(hass):
    hass.data = {}
    init.async_notify_backup_listeners(hass)


def test_notify_listeners_calls_all(hass):
    listeners = [Mock(), Mock()]
    hass.data[DATA_BACKUP_AGENT_LISTENERS] = listeners
    init.async_notify_backup_listeners(hass)
    for listener in listeners:
        listener.assert_called_once()
