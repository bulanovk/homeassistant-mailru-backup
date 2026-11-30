"""Tests for diagnostics redaction."""

from custom_components.mailru_cloud_backup import diagnostics


async def test_diagnostics_redacts_password(hass, mock_config_entry):
    original = dict(mock_config_entry.data)
    diag = await diagnostics.async_get_config_entry_diagnostics(hass, mock_config_entry)
    data = diag["data"]
    assert data["app_password"] == "**REDACTED**"
    assert data["email"] == "user@mail.ru"
    assert data["instance_folder"] == "Home"
    assert diag["backup_path"] == "/Home Assistant Backups/Home"
    # The entry data itself must not be mutated.
    assert mock_config_entry.data == original
