"""Tests for the Mail.ru Cloud config flow."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiowebdav2.exceptions import (
    AccessDeniedError,
    ConnectionExceptionError,
    NoConnectionError,
    UnauthorizedError,
)
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.data_entry_flow import AbortFlow, FlowResultType
from homeassistant.helpers.selector import TextSelector

from custom_components.mailru_cloud_backup import config_flow
from custom_components.mailru_cloud_backup.const import (
    CONF_APP_PASSWORD,
    CONF_EMAIL,
    CONF_INSTANCE_FOLDER,
)
from custom_components.mailru_cloud_backup.storage import FolderIsFileError

VALIDATE = "custom_components.mailru_cloud_backup.config_flow._validate_input"
CREATE_CLIENT = "custom_components.mailru_cloud_backup.config_flow.async_create_client"
ENSURE = "custom_components.mailru_cloud_backup.config_flow.async_ensure_folder"

USER_INPUT = {
    CONF_EMAIL: "user@mail.ru",
    CONF_APP_PASSWORD: "app-pw",
    CONF_INSTANCE_FOLDER: "Home",
}


def _flow(hass, source=SOURCE_USER):
    flow = config_flow.MailruCloudConfigFlow()
    flow.hass = hass
    # HA 2026.11: context is a plain instance attribute (class default is a
    # mappingproxy); the flow manager assigns a real dict.
    flow.context = {"source": source}
    return flow


def _reauth_flow(hass, mock_config_entry):
    hass.config_entries.async_get_known_entry = Mock(return_value=mock_config_entry)
    mock_config_entry.update_listeners = []
    flow = _flow(hass, source=SOURCE_REAUTH)
    flow.context["entry_id"] = mock_config_entry.entry_id
    return flow


def _schema_default(schema, key_name):
    for marker in schema.schema:
        if str(marker) == key_name:
            default = marker.default
            return default() if callable(default) else default
    raise AssertionError(f"{key_name} not in schema")


async def test_validate_input_ok(hass, mock_client):
    with (
        patch(CREATE_CLIENT, return_value=mock_client),
        patch(ENSURE, AsyncMock()) as ensure,
    ):
        errors = await config_flow._validate_input(hass, "user@mail.ru", "pw", "Home")
    assert errors == {}
    mock_client.check.assert_awaited_once()
    ensure.assert_awaited_once_with(mock_client, "/Home Assistant Backups/Home")


@pytest.mark.parametrize(
    ("err", "key"),
    [
        (UnauthorizedError("u"), "invalid_auth"),
        (AccessDeniedError("u"), "access_denied"),
        (ConnectionExceptionError(OSError("x")), "cannot_connect"),
        (NoConnectionError("h"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
    ],
)
async def test_validate_input_errors(hass, mock_client, err, key):
    mock_client.check.side_effect = err
    with patch(CREATE_CLIENT, return_value=mock_client):
        errors = await config_flow._validate_input(hass, "u", "pw", "Home")
    assert errors == {"base": key}


async def test_validate_input_check_false(hass, mock_client):
    mock_client.check.return_value = False
    with patch(CREATE_CLIENT, return_value=mock_client):
        errors = await config_flow._validate_input(hass, "u", "pw", "Home")
    assert errors == {"base": "cannot_connect"}


async def test_validate_input_folder_is_file(hass, mock_client):
    with (
        patch(CREATE_CLIENT, return_value=mock_client),
        patch(ENSURE, AsyncMock(side_effect=FolderIsFileError("/x"))),
    ):
        errors = await config_flow._validate_input(hass, "u", "pw", "Home")
    assert errors == {"base": "folder_is_file"}


async def test_validate_input_invalid_folder(hass, mock_client):
    with patch(CREATE_CLIENT, return_value=mock_client):
        errors = await config_flow._validate_input(hass, "u", "pw", "../x")
    assert errors == {"base": "invalid_folder"}


async def test_validate_input_unknown(hass, mock_client):
    mock_client.check.side_effect = RuntimeError("boom")
    with patch(CREATE_CLIENT, return_value=mock_client):
        errors = await config_flow._validate_input(hass, "u", "pw", "Home")
    assert errors == {"base": "unknown"}


async def test_user_form(hass):
    result = await _flow(hass).async_step_user()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    keys = {str(k) for k in result["data_schema"].schema}
    assert keys == {"email", "app_password", "instance_folder"}
    assert _schema_default(result["data_schema"], "instance_folder") == "Home"
    assert any(
        isinstance(v, TextSelector) for v in result["data_schema"].schema.values()
    )


async def test_user_success(hass):
    with patch(VALIDATE, AsyncMock(return_value={})):
        result = await _flow(hass).async_step_user(dict(USER_INPUT))
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "user@mail.ru"
    assert result["data"] == USER_INPUT
    assert result["context"]["unique_id"] == "user@mail.ru:home"


async def test_user_duplicate(hass, mock_config_entry):
    hass.config_entries.async_entry_for_domain_unique_id = Mock(
        return_value=mock_config_entry
    )
    with (
        patch(VALIDATE, AsyncMock(return_value={})),
        pytest.raises(AbortFlow) as exc,
    ):
        await _flow(hass).async_step_user(dict(USER_INPUT))
    assert exc.value.reason == "already_configured"


@pytest.mark.parametrize(
    "key",
    [
        "invalid_auth",
        "access_denied",
        "cannot_connect",
        "folder_is_file",
        "invalid_folder",
    ],
)
async def test_user_error_shows_form(hass, key):
    with patch(VALIDATE, AsyncMock(return_value={"base": key})):
        result = await _flow(hass).async_step_user(dict(USER_INPUT))
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": key}


async def test_user_cyrillic_folder(hass):
    data = {**USER_INPUT, CONF_INSTANCE_FOLDER: "Дом"}
    with patch(VALIDATE, AsyncMock(return_value={})):
        result = await _flow(hass).async_step_user(data)
    assert result["data"][CONF_INSTANCE_FOLDER] == "Дом"
    assert result["context"]["unique_id"] == "user@mail.ru:dom"


def test_suggest_folder_dedup(hass, mock_config_entry):
    hass.config_entries.async_entries = Mock(return_value=[mock_config_entry])
    assert config_flow._suggest_folder(hass) == "Home 2"


def test_suggest_folder_invalid_location(hass):
    hass.config.location_name = "../bad"
    assert config_flow._suggest_folder(hass) == "Home"


async def test_user_form_default_dedup(hass, mock_config_entry):
    hass.config_entries.async_entries = Mock(return_value=[mock_config_entry])
    result = await _flow(hass).async_step_user()
    assert _schema_default(result["data_schema"], "instance_folder") == "Home 2"


async def test_reauth_form(hass, mock_config_entry):
    flow = _reauth_flow(hass, mock_config_entry)
    result = await flow.async_step_reauth(mock_config_entry.data)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    keys = {str(k) for k in result["data_schema"].schema}
    assert keys == {"app_password"}


async def test_reauth_success(hass, mock_config_entry):
    flow = _reauth_flow(hass, mock_config_entry)
    await flow.async_step_reauth(mock_config_entry.data)
    with patch(VALIDATE, AsyncMock(return_value={})) as validate:
        result = await flow.async_step_reauth_confirm({CONF_APP_PASSWORD: "new-pw"})
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    validate.assert_awaited_once_with(hass, "user@mail.ru", "new-pw", "Home")
    hass.config_entries.async_update_entry.assert_called_once()
    kwargs = hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["data"] == {**mock_config_entry.data, CONF_APP_PASSWORD: "new-pw"}
    hass.config_entries.async_schedule_reload.assert_called_once_with("test_entry_id")


async def test_reauth_invalid(hass, mock_config_entry):
    flow = _reauth_flow(hass, mock_config_entry)
    await flow.async_step_reauth(mock_config_entry.data)
    with patch(VALIDATE, AsyncMock(return_value={"base": "invalid_auth"})):
        result = await flow.async_step_reauth_confirm({CONF_APP_PASSWORD: "bad"})
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    hass.config_entries.async_update_entry.assert_not_called()


def _reconfigure_flow(hass, mock_config_entry):
    hass.config_entries.async_get_known_entry = Mock(return_value=mock_config_entry)
    mock_config_entry.update_listeners = []
    flow = _flow(hass, source=SOURCE_RECONFIGURE)
    flow.context["entry_id"] = mock_config_entry.entry_id
    return flow


async def test_reconfigure_same_folder(hass, mock_config_entry):
    flow = _reconfigure_flow(hass, mock_config_entry)
    with patch(VALIDATE, AsyncMock(return_value={})):
        result = await flow.async_step_reconfigure(dict(USER_INPUT))
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    hass.config_entries.async_update_entry.assert_called_once()
    kwargs = hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["data"] == USER_INPUT
    assert kwargs["unique_id"] == "user@mail.ru:home"
    hass.config_entries.async_schedule_reload.assert_called_once_with("test_entry_id")


async def test_reconfigure_new_folder_shows_hint(hass, mock_config_entry):
    flow = _reconfigure_flow(hass, mock_config_entry)
    new_input = {**USER_INPUT, CONF_INSTANCE_FOLDER: "Dacha"}
    with patch(VALIDATE, AsyncMock(return_value={})):
        result = await flow.async_step_reconfigure(new_input)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "migration_hint"
    assert (
        result["description_placeholders"]["old_path"] == "/Home Assistant Backups/Home"
    )
    assert (
        result["description_placeholders"]["new_path"]
        == "/Home Assistant Backups/Dacha"
    )
    hass.config_entries.async_update_entry.assert_not_called()


async def test_migration_hint_confirm_moves_nothing(
    hass, mock_config_entry, mock_client
):
    flow = _reconfigure_flow(hass, mock_config_entry)
    new_input = {**USER_INPUT, CONF_INSTANCE_FOLDER: "Dacha"}
    with (
        patch(CREATE_CLIENT, return_value=mock_client),
        patch(ENSURE, AsyncMock()),
    ):
        await flow.async_step_reconfigure(new_input)
        result = await flow.async_step_migration_hint({})
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    kwargs = hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["data"] == new_input
    assert kwargs["unique_id"] == "user@mail.ru:dacha"
    # Nothing is moved or copied on the server — only existence checks ran.
    for recorded in mock_client.mock_calls:
        assert "move" not in recorded[0]
        assert "copy" not in recorded[0]


async def test_migration_hint_without_pending_aborts(hass, mock_config_entry):
    flow = _reconfigure_flow(hass, mock_config_entry)
    result = await flow.async_step_migration_hint({})
    assert result["type"] == FlowResultType.ABORT


async def test_reconfigure_email_change_recomputes_unique_id(hass, mock_config_entry):
    flow = _reconfigure_flow(hass, mock_config_entry)
    new_input = {**USER_INPUT, CONF_EMAIL: "other@mail.ru"}
    with patch(VALIDATE, AsyncMock(return_value={})):
        await flow.async_step_reconfigure(new_input)
    kwargs = hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["unique_id"] == "other@mail.ru:home"


async def test_reconfigure_collision_aborts(hass, mock_config_entry):
    other = Mock()
    other.entry_id = "other_entry"
    other.unique_id = "other@mail.ru:home"
    hass.config_entries.async_entries = Mock(return_value=[mock_config_entry, other])
    flow = _reconfigure_flow(hass, mock_config_entry)
    new_input = {**USER_INPUT, CONF_EMAIL: "other@mail.ru"}
    with patch(VALIDATE, AsyncMock(return_value={})):
        result = await flow.async_step_reconfigure(new_input)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    hass.config_entries.async_update_entry.assert_not_called()


async def test_reconfigure_form_keeps_folder(hass, mock_config_entry):
    mock_config_entry.data = {**mock_config_entry.data, CONF_INSTANCE_FOLDER: "Dacha"}
    flow = _reconfigure_flow(hass, mock_config_entry)
    result = await flow.async_step_reconfigure()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert _schema_default(result["data_schema"], "instance_folder") == "Dacha"
