"""Consistency checks for UI strings used by the config flow."""

import json
from pathlib import Path

COMPONENT = (
    Path(__file__).resolve().parents[3] / "custom_components" / "mailru_cloud_backup"
)

FILES = ("strings.json", "translations/en.json", "translations/ru.json")


def _load(name: str) -> dict:
    return json.loads((COMPONENT / name).read_text(encoding="utf-8"))


def _leaves(node, path=()):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, path + (key,))
    else:
        yield path, node


def test_strings_cover_flow():
    config = _load("strings.json")["config"]
    for step in ("user", "reauth_confirm", "migration_hint"):
        assert step in config["step"], step
    for error in (
        "invalid_auth",
        "access_denied",
        "cannot_connect",
        "folder_is_file",
        "invalid_folder",
        "unknown",
    ):
        assert error in config["error"], error
    assert "already_configured" in config["abort"]


def test_translations_match_strings():
    assert _load("strings.json") == _load("translations/en.json")


def test_russian_keys_match_english():
    en = {path for path, _ in _leaves(_load("translations/en.json"))}
    ru = {path for path, _ in _leaves(_load("translations/ru.json"))}
    assert ru == en


def test_no_empty_values():
    for name in FILES:
        for path, text in _leaves(_load(name)):
            assert isinstance(text, str) and text.strip(), (name, path)


def test_no_angle_brackets():
    """HA frontend rejects <...> in markdown as INVALID_TAG."""
    for name in FILES:
        for path, text in _leaves(_load(name)):
            assert "<" not in text, (name, path)


def test_ru_folder_not_auth_boundary():
    desc = _load("translations/ru.json")["config"]["step"]["user"]["description"]
    assert "не является границей доступа" in desc
