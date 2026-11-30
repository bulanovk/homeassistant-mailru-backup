"""Config flow for the Mail.ru Cloud backup integration."""

from collections.abc import Mapping
import logging
from typing import Any

from aiowebdav2.exceptions import AccessDeniedError, UnauthorizedError, WebDavError
import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import CONF_APP_PASSWORD, CONF_EMAIL, CONF_INSTANCE_FOLDER, DOMAIN
from .paths import (
    InvalidPathError,
    make_unique_id,
    resolve_base_path,
    validate_instance_folder,
)
from .storage import FolderIsFileError, async_ensure_folder
from .webdav_client import async_create_client

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _suggest_folder(hass: HomeAssistant) -> str:
    """Suggest the location name, made unique among existing entries."""
    base = hass.config.location_name.strip()
    try:
        validate_instance_folder(base)
    except InvalidPathError:
        base = "Home"
    taken = {
        entry.data.get(CONF_INSTANCE_FOLDER)
        for entry in hass.config_entries.async_entries(DOMAIN)
    }
    name, number = base, 2
    while name in taken:
        name = f"{base} {number}"
        number += 1
    return name


async def _validate_input(
    hass: HomeAssistant, username: str, password: str, folder: str
) -> dict[str, str]:
    """Validate credentials and the backup folder; return errors."""
    try:
        validate_instance_folder(folder)
        base_path = resolve_base_path({CONF_INSTANCE_FOLDER: folder})
    except InvalidPathError:
        return {"base": "invalid_folder"}

    client = async_create_client(hass, username, password)
    try:
        if not await client.check():
            return {"base": "cannot_connect"}
        await async_ensure_folder(client, base_path)
    except UnauthorizedError:
        return {"base": "invalid_auth"}
    except AccessDeniedError:
        return {"base": "access_denied"}
    except FolderIsFileError:
        return {"base": "folder_is_file"}
    except (WebDavError, TimeoutError):
        return {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error")
        return {"base": "unknown"}
    return {}


class MailruCloudConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Mail.ru Cloud Backup."""

    VERSION = 1

    _reconfigure_pending: tuple[str, str, dict[str, Any]] | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            folder = user_input[CONF_INSTANCE_FOLDER].strip()
            errors = await _validate_input(
                self.hass,
                user_input[CONF_EMAIL],
                user_input[CONF_APP_PASSWORD],
                folder,
            )
            if not errors:
                unique_id = make_unique_id(user_input[CONF_EMAIL], folder)
                data = {
                    CONF_EMAIL: user_input[CONF_EMAIL],
                    CONF_APP_PASSWORD: user_input[CONF_APP_PASSWORD],
                    CONF_INSTANCE_FOLDER: folder,
                }
                if self.source == SOURCE_RECONFIGURE:
                    return await self._async_finish_reconfigure(
                        unique_id, user_input[CONF_EMAIL], data
                    )
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=user_input[CONF_EMAIL], data=data)

        if self.source == SOURCE_RECONFIGURE:
            default_folder = self._get_reconfigure_entry().data.get(
                CONF_INSTANCE_FOLDER
            ) or _suggest_folder(self.hass)
        else:
            default_folder = _suggest_folder(self.hass)

        return self.async_show_form(
            step_id="user",
            # HA >= 2026.11 aliases voluptuous to probatio at runtime, so this
            # is a probatio.Schema there; the stub still names probatio only.
            data_schema=vol.Schema(  # type: ignore[arg-type]
                {
                    vol.Required(CONF_EMAIL): str,
                    vol.Required(CONF_APP_PASSWORD): PASSWORD_SELECTOR,
                    vol.Required(CONF_INSTANCE_FOLDER, default=default_folder): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change credentials or the backup folder of an existing entry."""
        return await self.async_step_user(user_input)

    async def _async_finish_reconfigure(
        self, unique_id: str, title: str, data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Apply the reconfiguration; hint when the backup path changes."""
        entry = self._get_reconfigure_entry()
        for other in self._async_current_entries():
            if other.entry_id != entry.entry_id and other.unique_id == unique_id:
                return self.async_abort(reason="already_configured")
        if resolve_base_path(entry.data) == resolve_base_path(data):
            return self.async_update_reload_and_abort(
                entry, unique_id=unique_id, title=title, data=data
            )
        self._reconfigure_pending = (unique_id, title, data)
        return self.async_show_form(
            step_id="migration_hint",
            description_placeholders={
                "old_path": resolve_base_path(entry.data),
                "new_path": resolve_base_path(data),
            },
        )

    async def async_step_migration_hint(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Apply the reconfiguration after the user has read the hint.

        Nothing is moved on the server; the user moves files manually.
        """
        pending = self._reconfigure_pending
        if pending is None:
            return self.async_abort(reason="unknown")
        unique_id, title, data = pending
        if user_input is None:
            return self.async_show_form(
                step_id="migration_hint",
                description_placeholders={
                    "old_path": resolve_base_path(self._get_reconfigure_entry().data),
                    "new_path": resolve_base_path(data),
                },
            )
        return self.async_update_reload_and_abort(
            self._get_reconfigure_entry(),
            unique_id=unique_id,
            title=title,
            data=data,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm reauthentication with a new app password."""
        reauth_entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await _validate_input(
                self.hass,
                reauth_entry.data[CONF_EMAIL],
                user_input[CONF_APP_PASSWORD],
                reauth_entry.data[CONF_INSTANCE_FOLDER],
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_APP_PASSWORD: user_input[CONF_APP_PASSWORD]},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(  # type: ignore[arg-type]
                {vol.Required(CONF_APP_PASSWORD): PASSWORD_SELECTOR}
            ),
            errors=errors,
            description_placeholders={"email": reauth_entry.data[CONF_EMAIL]},
        )
