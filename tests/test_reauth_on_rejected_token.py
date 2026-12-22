"""A rejected refresh token is posted once, stops the retries and starts the reauth flow."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.mbapi2020.coordinator import MBAPI2020DataUpdateCoordinator
from custom_components.mbapi2020.errors import MbapiError, MBAuthError, MBAuthTemporaryError
from custom_components.mbapi2020.websocket import STATE_CONNECTED, Websocket

from .fixtures.build import SYNTH_VIN
from .test_oauth_timeout import TOKEN_RESPONSE, make_context, make_error_context, make_oauth, make_session

REJECTED = '{"code":"invalid_grant","errors":[]}'


def test_a_rejected_refresh_token_is_posted_only_once() -> None:
    """Concurrent and later callers get the auth error without another request."""
    session = make_session()
    session.request.side_effect = [make_context({}), make_error_context(400, REJECTED)]
    oauth, _, _ = make_oauth(session)

    async def run() -> list:
        first = await asyncio.gather(
            oauth.async_get_cached_token(), oauth.async_get_cached_token(), return_exceptions=True
        )
        return [*first, *await asyncio.gather(oauth.async_get_cached_token(), return_exceptions=True)]

    results = asyncio.run(run())

    assert [type(result) for result in results] == [MBAuthError] * 3
    assert session.request.call_count == 2  # preflight and one token request


def test_a_new_token_works_after_a_rejection() -> None:
    """The memory of the rejection is bound to that refresh token, not to the instance."""
    session = make_session()
    session.request.side_effect = [
        make_context({}),
        make_error_context(400, REJECTED),
        make_context({}),
        make_context(TOKEN_RESPONSE),
    ]
    oauth, _, _ = make_oauth(session)

    async def run() -> dict:
        with pytest.raises(MBAuthError):
            await oauth.async_get_cached_token()
        oauth.token = {"access_token": "a", "refresh_token": "another-refresh-token", "expires_at": 0}
        return await oauth.async_get_cached_token()

    assert asyncio.run(run())["access_token"] == "new-test-token"


def make_socket(handler) -> tuple[Websocket, MagicMock]:
    """Build a websocket whose single connection attempt is the given coroutine function."""
    entry = MagicMock()
    socket = Websocket.__new__(Websocket)  # bypass __init__: no hass, no session, no network
    socket._LOGGER = MagicMock()  # noqa: SLF001
    socket._hass = MagicMock()  # noqa: SLF001
    socket.oauth = SimpleNamespace(_config_entry=entry)
    socket.is_stopping = False
    socket.connection_state = "unknown"
    socket.ws_connect_retry_counter = 0
    for name in ("_watchdog", "_pingwatchdog", "_reconnectwatchdog", "component_reload_watcher"):
        setattr(socket, name, MagicMock(trigger=AsyncMock()))
    socket._websocket_handler = handler  # noqa: SLF001
    return socket, entry


def test_the_websocket_stops_and_starts_reauth_on_a_rejected_token() -> None:
    """No retry, no armed watchdog, both handler loops told to end."""
    handler = AsyncMock(side_effect=MBAuthError("rejected"))
    socket, entry = make_socket(handler)

    with patch("custom_components.mbapi2020.websocket.asyncio.sleep", AsyncMock(side_effect=AssertionError("waits to retry"))):
        asyncio.run(socket._start_websocket_handler(SimpleNamespace(closed=False)))  # noqa: SLF001

    handler.assert_awaited_once()
    entry.async_start_reauth.assert_called_once_with(socket._hass)  # noqa: SLF001
    assert socket.is_stopping is True
    assert socket.connection_state != STATE_CONNECTED
    socket._reconnectwatchdog.cancel.assert_called()  # noqa: SLF001
    socket.component_reload_watcher.cancel.assert_called()


def test_the_websocket_retries_after_a_temporary_auth_error() -> None:
    """An outage of the token endpoint is still retried and starts no reauth."""
    calls = 0

    async def handler(_session) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            socket.is_stopping = True
        raise MBAuthTemporaryError("HTTP 503")

    socket, entry = make_socket(handler)

    with patch("custom_components.mbapi2020.websocket.asyncio.sleep", AsyncMock()):
        asyncio.run(socket._start_websocket_handler(SimpleNamespace(closed=False)))  # noqa: SLF001

    assert calls == 2
    entry.async_start_reauth.assert_not_called()


@pytest.mark.parametrize(
    ("raised", "expected"),
    [(MBAuthError("rejected"), MBAuthError), (MBAuthTemporaryError("HTTP 503"), MbapiError)],
)
def test_the_coordinator_lets_only_the_auth_error_through(raised: Exception, expected: type[Exception]) -> None:
    """Home Assistant starts the reauth flow and stops polling on ConfigEntryAuthFailed."""
    coordinator = object.__new__(MBAPI2020DataUpdateCoordinator)
    coordinator.entry_setup_complete = True
    coordinator.client = SimpleNamespace(cars={SYNTH_VIN: None}, update_poll_states=AsyncMock(side_effect=raised))

    with pytest.raises(expected):
        asyncio.run(coordinator._async_update_data())  # noqa: SLF001
