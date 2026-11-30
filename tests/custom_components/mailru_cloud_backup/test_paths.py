"""Tests for storage path helpers."""

import pytest

from custom_components.mailru_cloud_backup.const import CONF_INSTANCE_FOLDER
from custom_components.mailru_cloud_backup.paths import (
    InvalidPathError,
    folder_chain,
    join_filename,
    make_unique_id,
    resolve_base_path,
    validate_instance_folder,
)


@pytest.mark.parametrize("ok", ["home", "Дом", "Дача 2", "дом/гараж", "a/b/c"])
def test_validate_instance_folder_accepts(ok):
    assert validate_instance_folder(ok) == ok


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " home",
        "home ",
        "/home",
        "home/",
        "a//b",
        ".",
        "a/../b",
        "a/./b",
        "a\\b",
        "a:b",
        "50%",
        "a?b",
        "a#b",
        "a\x00b",
        "a\nb",
    ],
)
def test_validate_instance_folder_rejects(bad):
    with pytest.raises(InvalidPathError):
        validate_instance_folder(bad)


def test_resolve_base_path():
    cfg = {CONF_INSTANCE_FOLDER: "Home"}
    assert resolve_base_path(cfg) == "/Home Assistant Backups/Home"


def test_resolve_base_path_nested_cyrillic():
    cfg = {CONF_INSTANCE_FOLDER: "дом/гараж"}
    assert resolve_base_path(cfg) == "/Home Assistant Backups/дом/гараж"


def test_resolve_base_path_invalid_raises():
    cfg = {CONF_INSTANCE_FOLDER: "../x"}
    with pytest.raises(InvalidPathError):
        resolve_base_path(cfg)


def test_join():
    assert join_filename("/a", "b.tar") == "/a/b.tar"


def test_join_trailing_slash():
    assert join_filename("/a/", "b.tar") == "/a/b.tar"


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\\b"])
def test_join_rejects(bad):
    with pytest.raises(InvalidPathError):
        join_filename("/a", bad)


def test_join_allows_colon_in_name():
    assert join_filename("/x", "b 12:00.tar") == "/x/b 12:00.tar"


def test_chain_single():
    assert folder_chain("/Home Assistant Backups") == ["/Home Assistant Backups"]


def test_chain_nested():
    assert folder_chain("/Home Assistant Backups/Home") == [
        "/Home Assistant Backups",
        "/Home Assistant Backups/Home",
    ]


def test_chain_root_only():
    assert folder_chain("/") == []


@pytest.mark.parametrize(
    ("email", "folder", "expected"),
    [
        # Фактический slugify HA: кириллица транслитерируется, пробел → "_".
        ("User@Mail.ru", "Дом 2", "user@mail.ru:dom_2"),
        ("user@mail.ru", "Home", "user@mail.ru:home"),
        ("user@mail.ru", "Home Assistant", "user@mail.ru:home_assistant"),
    ],
)
def test_make_unique_id_is_ascii_slug(email, folder, expected):
    assert make_unique_id(email, folder) == expected
