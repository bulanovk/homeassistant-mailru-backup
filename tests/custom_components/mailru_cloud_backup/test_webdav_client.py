"""Tests for the WebDAV client factory and request retry."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import ClientConnectionError, ClientTimeout
from aiowebdav2.client import ClientOptions
from aiowebdav2.exceptions import UnauthorizedError

from custom_components.mailru_cloud_backup import webdav_client
from custom_components.mailru_cloud_backup.const import CHUNK_SIZE, WEBDAV_URL
from custom_components.mailru_cloud_backup.webdav_client import RetryingClient


def make_retrying_client(session):
    """Build a RetryingClient around a mocked aiohttp session."""
    return RetryingClient(
        url=WEBDAV_URL,
        username="u@mail.ru",
        password="pw",
        options=ClientOptions(session=session, timeout=ClientTimeout(total=30)),
    )


async def test_retry_once_on_timeout():
    # Mail.ru stalls single requests past the timeout; the next one succeeds.
    ok = Mock(status=200)
    session = Mock(request=AsyncMock(side_effect=[TimeoutError(), ok]))
    client = make_retrying_client(session)
    assert await client.execute_request("check", "/x") is ok
    assert session.request.await_count == 2


async def test_retry_once_on_connection_error():
    ok = Mock(status=200)
    session = Mock(request=AsyncMock(side_effect=[ClientConnectionError(), ok]))
    client = make_retrying_client(session)
    assert await client.execute_request("check", "/x") is ok
    assert session.request.await_count == 2


async def test_retry_gives_up_after_second_failure():
    session = Mock(request=AsyncMock(side_effect=[TimeoutError(), TimeoutError()]))
    client = make_retrying_client(session)
    with pytest.raises(TimeoutError):
        await client.execute_request("check", "/x")
    assert session.request.await_count == 2


async def test_upload_never_retried():
    # A streaming body cannot be replayed; retry would upload a partial file.
    session = Mock(request=AsyncMock(side_effect=[TimeoutError(), Mock(status=200)]))
    client = make_retrying_client(session)
    with pytest.raises(TimeoutError):
        await client.execute_request("upload", "/x", data=b"payload")
    assert session.request.await_count == 1


async def test_auth_error_not_retried():
    session = Mock(request=AsyncMock(side_effect=[Mock(status=401), Mock(status=200)]))
    client = make_retrying_client(session)
    with pytest.raises(UnauthorizedError):
        await client.execute_request("check", "/x")
    assert session.request.await_count == 1


def test_async_create_client(hass):
    session = object()
    with (
        patch.object(
            webdav_client, "async_get_clientsession", return_value=session
        ) as mock_session,
        patch.object(webdav_client, "RetryingClient") as mock_client,
    ):
        client = webdav_client.async_create_client(hass, "u@mail.ru", "pw")

    mock_session.assert_called_once_with(hass)
    mock_client.assert_called_once()
    kwargs = mock_client.call_args.kwargs
    assert kwargs["url"] == WEBDAV_URL
    assert kwargs["username"] == "u@mail.ru"
    assert kwargs["password"] == "pw"
    options = kwargs["options"]
    assert isinstance(options, ClientOptions)
    assert options.session is session
    assert options.timeout == ClientTimeout(total=30)
    assert options.chunk_size == CHUNK_SIZE
    assert options.verify_ssl is True
    assert client is mock_client.return_value
