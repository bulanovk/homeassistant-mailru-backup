"""Pytest fixtures for Mail.ru Cloud backup integration tests.

Modules are loaded via importlib in dependency order (ported from the
reference repo) so the test package never shadows the real component.
"""

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, Mock

if sys.platform == "win32":
    from asyncio import WindowsSelectorEventLoopPolicy

    asyncio.set_event_loop_policy(WindowsSelectorEventLoopPolicy())


def pytest_configure(config):
    """Use WindowsSelectorEventLoopPolicy on Windows."""
    if sys.platform == "win32":
        from asyncio import WindowsSelectorEventLoopPolicy

        asyncio.set_event_loop_policy(WindowsSelectorEventLoopPolicy())


# Remove test directories from sys.path to prevent namespace conflicts
test_dir = Path(__file__).parent
sys.path = [
    p for p in sys.path if str(test_dir) not in p and str(test_dir.parent) not in p
]

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
COMPONENT_DIR = PROJECT_ROOT / "custom_components" / "mailru_cloud_backup"
PKG = "custom_components.mailru_cloud_backup"

if PKG not in sys.modules:
    _parent = ModuleType(PKG)
    _parent.__path__ = [str(COMPONENT_DIR)]
    sys.modules[PKG] = _parent

_MODULE_ORDER = (
    "const",
    "paths",
    "storage",
    "webdav_client",
    "__init__",
    "backup",
    "config_flow",
    "diagnostics",
)


def load_module(name: str) -> ModuleType:
    """Load a component module by name, skipping nothing: raise if missing."""
    full = PKG if name == "__init__" else f"{PKG}.{name}"
    cached = sys.modules.get(full)
    if cached is not None and getattr(cached, "__file__", None):
        return cached
    path = COMPONENT_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(full, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


# Preload modules that already exist, in dependency order.
for _name in _MODULE_ORDER:
    if (COMPONENT_DIR / f"{_name}.py").exists():
        load_module(_name)

import pytest  # noqa: E402
from aiowebdav2.client import Client  # noqa: E402
from aiowebdav2.models import QuotaInfo  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402


@pytest.fixture
def hass():
    """Minimal HomeAssistant mock."""
    h = Mock(spec=HomeAssistant)
    h.config = Mock()
    h.config.location_name = "Home"
    h.config_entries = Mock()
    h.config_entries.flow = Mock()
    h.config_entries.flow.async_init = AsyncMock()
    h.config_entries.flow.async_configure = AsyncMock()
    h.config_entries.async_loaded_entries = Mock(return_value=[])
    h.config_entries.async_entries = Mock(return_value=[])
    h.config_entries.async_entry_for_domain_unique_id = Mock(return_value=None)
    h.config_entries.async_get_known_entry = Mock(return_value=None)
    h.config_entries.async_update_entry = Mock(return_value=True)
    h.config_entries.async_schedule_reload = Mock()
    h.config_entries.flow.async_progress_by_handler = Mock(return_value=[])
    h.data = {}

    async def _executor_job(func, *args):
        return func(*args)

    h.async_add_executor_job = AsyncMock(side_effect=_executor_job)
    return h


@pytest.fixture
def mock_config_entry():
    """Config entry mock with default data."""
    entry = Mock()
    entry.entry_id = "test_entry_id"
    entry.domain = "mailru_cloud_backup"
    entry.title = "user@mail.ru"
    entry.unique_id = "user@mail.ru:home"
    entry.data = {
        "email": "user@mail.ru",
        "app_password": "test-app-password",
        "instance_folder": "Home",
    }
    entry.runtime_data = None
    entry.async_on_unload = Mock()
    entry.async_on_state_change = Mock(return_value=lambda: None)
    entry.async_start_reauth = Mock()
    return entry


@pytest.fixture
def download_chunks():
    """Chunks yielded by the mocked download stream."""
    return [b"chunk-1", b"chunk-2"]


@pytest.fixture
def mock_client(download_chunks):
    """AsyncMock of aiowebdav2 0.6.x Client."""
    client = AsyncMock(spec=Client)
    client.check = AsyncMock(return_value=True)
    client.is_dir = AsyncMock(return_value=True)
    client.list_files = AsyncMock(return_value=[])
    client.info = AsyncMock(return_value={})
    client.mkdir = AsyncMock(return_value=True)
    client.quota = AsyncMock(
        return_value=QuotaInfo(available_bytes=10 * 2**30, used_bytes=2**30)
    )
    client.upload_iter = AsyncMock()
    client.clean = AsyncMock()

    async def _download_iter(remote_path, *, timeout=None):
        async def _gen():
            for chunk in download_chunks:
                yield chunk

        return _gen()

    client.download_iter = AsyncMock(side_effect=_download_iter)
    return client
