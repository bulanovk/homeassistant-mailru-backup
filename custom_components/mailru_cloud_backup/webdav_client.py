"""WebDAV client factory for Mail.ru Cloud."""

from collections.abc import AsyncIterable
import logging
from typing import IO

from aiohttp import ClientResponse, ClientTimeout
from aiowebdav2.client import Client, ClientOptions
from aiowebdav2.exceptions import ConnectionExceptionError, NoConnectionError
from aiowebdav2.typing_helper import AsyncWriteBuffer
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CHUNK_SIZE, SETUP_TIMEOUT_SECONDS, WEBDAV_URL

_LOGGER = logging.getLogger(__name__)


class RetryingClient(Client):
    """WebDAV client that retries a failed request once.

    Mail.ru WebDAV intermittently stalls individual requests past the
    timeout while the very next request to the same resource succeeds
    (observed live 2026-11-30: PROPFIND after PUT and during folder
    ensure). Without a retry one stalled request fails the whole backup.

    Streaming uploads are never retried: the body iterator cannot be
    replayed, and a blind retry could store a partial archive.
    """

    async def execute_request(
        self,
        action: str,
        path: str,
        data: (
            list[tuple[str, str | int | bool]]
            | bytes
            | AsyncIterable[bytes]
            | AsyncWriteBuffer
            | IO[bytes]
            | str
            | None
        ) = None,
        headers_ext: dict[str, str] | None = None,
        *,
        timeout: ClientTimeout | None = None,
    ) -> ClientResponse:
        """Execute a request, retrying connection-level failures once."""
        try:
            return await super().execute_request(
                action, path, data, headers_ext, timeout=timeout
            )
        except (TimeoutError, NoConnectionError, ConnectionExceptionError) as err:
            if action == "upload":
                raise
            _LOGGER.warning(
                "Mail.ru WebDAV %s %s failed (%r); retrying once", action, path, err
            )
            return await super().execute_request(
                action, path, data, headers_ext, timeout=timeout
            )


@callback
def async_create_client(hass: HomeAssistant, username: str, password: str) -> Client:
    """Create a WebDAV client bound to the HA aiohttp session."""
    return RetryingClient(
        url=WEBDAV_URL,
        username=username,
        password=password,
        options=ClientOptions(
            verify_ssl=True,
            session=async_get_clientsession(hass),
            timeout=ClientTimeout(total=SETUP_TIMEOUT_SECONDS),
            chunk_size=CHUNK_SIZE,
        ),
    )
