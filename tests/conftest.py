"""Root conftest: Windows compatibility mocks (ported from reference repo)."""

import sys

# On Windows, mock Unix-only modules before importing homeassistant.runner
if sys.platform == "win32":
    import types

    fcntl_mock = types.ModuleType("fcntl")
    fcntl_mock.fcntl = lambda *args, **kwargs: 0
    fcntl_mock.F_GETFL = 0
    fcntl_mock.F_SETFL = 0
    fcntl_mock.O_NONBLOCK = 0
    sys.modules["fcntl"] = fcntl_mock

    resource_mock = types.ModuleType("resource")
    resource_mock.getrlimit = lambda *args: (0, 0)
    resource_mock.setrlimit = lambda *args, **kwargs: None
    resource_mock.RLIMIT_NOFILE = 0
    sys.modules["resource"] = resource_mock
