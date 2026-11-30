"""Diagnostics support for Mail.ru Cloud Backup."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import MailruConfigEntry
from .const import TO_REDACT
from .paths import resolve_base_path


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MailruConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return {
        "data": async_redact_data(entry.data, TO_REDACT),
        "backup_path": resolve_base_path(entry.data),
    }
