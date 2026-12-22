"""The limits on password logins and reloads during a 429 block survive the reloads they cause."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from aiohttp import WSServerHandshakeError
import pytest

from custom_components.mbapi2020 import websocket as websocket_module
from custom_components.mbapi2020.const import DOMAIN
from custom_components.mbapi2020.websocket import MAX_RELOGIN_ATTEMPTS, Websocket


class Reloads:
    """One config entry whose websocket is replaced by every reload."""

    def __init__(self, login: AsyncMock, entry_id: str = "test-entry") -> None:
        """Keep hass and the entry, which outlive the websocket."""
        self.hass = SimpleNamespace(data={DOMAIN: {}})
        self.entry = SimpleNamespace(entry_id=entry_id, data={"username": "u", "password": "p"})
        self.login = login

    async def new_socket(self) -> Websocket:
        """Return the websocket of the next reload."""
        oauth = SimpleNamespace(_config_entry=self.entry, async_login_new=self.login)
        return Websocket(self.hass, oauth, "Europe")

    async def blocked_connect(self, socket: Websocket, rounds: int = 1) -> None:
        """Let the server refuse the given number of handshakes with a 429."""
        attempts = 0

        async def handler(_session) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == rounds:
                socket.is_stopping = True
            raise WSServerHandshakeError(MagicMock(), (), status=429)

        socket._websocket_handler = handler  # noqa: SLF001
        socket.component_reload_watcher = MagicMock(trigger=AsyncMock())
        await socket._start_websocket_handler(SimpleNamespace(closed=False))  # noqa: SLF001


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(websocket_module.asyncio, "sleep", AsyncMock())


@pytest.mark.parametrize(
    ("login", "expected_logins"),
    [(AsyncMock(return_value={}), 1), (AsyncMock(side_effect=RuntimeError("refused")), MAX_RELOGIN_ATTEMPTS)],
)
def test_reloads_do_not_allow_new_password_logins(
    login: AsyncMock, expected_logins: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One success, or the maximum of failures, holds for the whole block."""
    login.reset_mock()
    monkeypatch.setattr(websocket_module, "RELOGIN_MIN_INTERVAL", 0)

    async def run() -> None:
        reloads = Reloads(login)
        for _ in range(4):
            await reloads.blocked_connect(await reloads.new_socket(), rounds=2)

    asyncio.run(run())

    assert login.await_count == expected_logins


def test_the_last_backup_reload_is_known_after_the_reload() -> None:
    """Otherwise every reload may cause the next one after five minutes."""

    async def run() -> Websocket:
        reloads = Reloads(AsyncMock())
        (await reloads.new_socket())._last_backup_reload_time = 1000.0  # noqa: SLF001
        return await reloads.new_socket()

    socket = asyncio.run(run())
    socket._blocked_since_time = 1100.0  # noqa: SLF001

    assert socket._last_backup_reload_time == 1000.0  # noqa: SLF001
    assert socket._should_trigger_backup_reload(1000.0 + 1799) is False  # noqa: SLF001


def test_another_entry_has_its_own_limits() -> None:
    """The limits belong to one account."""

    async def run() -> int:
        first = Reloads(AsyncMock())
        (await first.new_socket())._relogin_429_attempts = 2  # noqa: SLF001
        first.entry = SimpleNamespace(entry_id="other-entry", data={})
        return (await first.new_socket())._relogin_429_attempts  # noqa: SLF001

    assert asyncio.run(run()) == 0


def test_a_429_after_an_earlier_reconnect_is_a_block() -> None:
    """The flag an earlier network problem left behind must not read as unblocked."""

    async def run() -> Websocket:
        reloads = Reloads(AsyncMock())
        reloads.hass.config_entries = MagicMock()
        socket = await reloads.new_socket()
        socket.ws_connect_retry_counter_reseted = True
        await reloads.blocked_connect(socket)
        await socket._blocked_account_reload_check()  # noqa: SLF001
        return socket

    socket = asyncio.run(run())

    assert socket.account_blocked is True
    socket._hass.config_entries.async_schedule_reload.assert_not_called()  # noqa: SLF001


def test_a_connection_between_two_blocks_does_not_allow_a_new_password_login(monkeypatch: pytest.MonkeyPatch) -> None:
    """A handshake that succeeds resets the attempts; the time between two logins still holds."""
    login = AsyncMock(return_value={})
    now = [10_000.0]
    monkeypatch.setattr(websocket_module.time, "time", lambda: now[0])

    async def run() -> None:
        reloads = Reloads(login)
        for _ in range(5):
            socket = await reloads.new_socket()
            await reloads.blocked_connect(socket)
            socket._relogin_429_attempts = 0  # noqa: SLF001 - what a successful handshake does
            now[0] += 60
        now[0] += websocket_module.RELOGIN_MIN_INTERVAL
        await reloads.blocked_connect(await reloads.new_socket())

    asyncio.run(run())

    assert login.await_count == 2
