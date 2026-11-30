"""Tests for recursive folder creation."""

from unittest.mock import call

import pytest
from aiowebdav2.exceptions import ConflictError

from custom_components.mailru_cloud_backup.storage import (
    FolderIsFileError,
    async_ensure_folder,
)

BASE = "/Home Assistant Backups/Home"
LEVELS = ["/Home Assistant Backups", "/Home Assistant Backups/Home"]


async def test_all_folders_exist_no_mkdir(mock_client):
    await async_ensure_folder(mock_client, BASE)
    mock_client.mkdir.assert_not_called()
    assert mock_client.check.await_args_list == [call(p) for p in LEVELS]


async def test_missing_folders_created_per_level(mock_client):
    mock_client.check.return_value = False
    await async_ensure_folder(mock_client, BASE)
    assert mock_client.mkdir.await_args_list == [call(p) for p in LEVELS]


async def test_file_at_level_raises(mock_client):
    mock_client.is_dir.return_value = False
    with pytest.raises(FolderIsFileError) as exc:
        await async_ensure_folder(mock_client, BASE)
    assert exc.value.path == LEVELS[0]


async def test_file_at_nested_level_raises(mock_client):
    mock_client.is_dir.side_effect = [True, False]
    with pytest.raises(FolderIsFileError) as exc:
        await async_ensure_folder(mock_client, BASE)
    assert exc.value.path == LEVELS[1]


async def test_mkdir_conflict_file_raises(mock_client):
    mock_client.check.return_value = False
    mock_client.mkdir.side_effect = ConflictError(LEVELS[0], "conflict")
    mock_client.is_dir.return_value = False
    with pytest.raises(FolderIsFileError) as exc:
        await async_ensure_folder(mock_client, BASE)
    assert exc.value.path == LEVELS[0]


async def test_mkdir_conflict_dir_ok(mock_client):
    mock_client.check.return_value = False
    mock_client.mkdir.side_effect = ConflictError(LEVELS[0], "conflict")
    mock_client.is_dir.return_value = True
    await async_ensure_folder(mock_client, BASE)
    assert mock_client.mkdir.await_count == 2


async def test_mixed_existing_and_missing(mock_client):
    mock_client.check.side_effect = [True, False]
    await async_ensure_folder(mock_client, BASE)
    assert mock_client.mkdir.await_args_list == [call(LEVELS[1])]
