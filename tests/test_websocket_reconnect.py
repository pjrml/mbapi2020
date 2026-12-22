"""Regression tests for websocket reconnects after an aborted handshake."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.mbapi2020 import websocket as websocket_module
from custom_components.mbapi2020.websocket import Websocket


def make_socket(monkeypatch: pytest.MonkeyPatch, handler) -> Websocket:
    """Build a websocket whose handler task runs the given coroutine function."""
    socket = Websocket.__new__(Websocket)  # bypass __init__: no hass, no session, no network
    socket._LOGGER = MagicMock()  # noqa: SLF001
    socket._hass = SimpleNamespace(bus=SimpleNamespace(async_listen_once=MagicMock()))  # noqa: SLF001
    socket.ha_stop_handler = None
    socket.is_connecting = False
    socket.paused_until = None
    socket.is_stopping = False
    socket._connect_internal_active_count = 0  # noqa: SLF001
    socket._queue_task = None  # noqa: SLF001
    socket._websocket_task = None  # noqa: SLF001
    socket._on_data_received = None  # noqa: SLF001
    socket._start_queue_handler = AsyncMock()  # noqa: SLF001
    socket._start_websocket_handler = handler  # noqa: SLF001
    socket._cleanup_tasks = AsyncMock()  # noqa: SLF001
    monkeypatch.setattr(websocket_module, "async_get_clientsession", lambda *_: MagicMock())
    return socket


def test_reconnect_after_handler_cancelled_before_handshake(monkeypatch: pytest.MonkeyPatch) -> None:
    """A handler cancelled while waiting after a 429 must not block the next connect."""
    calls = 0

    async def handler(_session) -> None:
        nonlocal calls
        calls += 1
        socket.is_connecting = True  # set by _websocket_handler before ws_connect
        raise asyncio.CancelledError  # cancelled by async_stop during the retry sleep

    socket = make_socket(monkeypatch, handler)

    async def run() -> None:
        await socket._async_connect_internal()  # noqa: SLF001
        await socket._async_connect_internal()  # noqa: SLF001

    asyncio.run(run())

    assert calls == 2
    assert socket.is_connecting is False


def test_concurrent_connect_is_still_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """While one connect is running, a second call returns at once."""
    calls = 0
    gate: dict[str, asyncio.Event] = {}

    async def handler(_session) -> None:
        nonlocal calls
        calls += 1
        await gate["open"].wait()

    socket = make_socket(monkeypatch, handler)

    async def run() -> None:
        gate["open"] = asyncio.Event()
        first = asyncio.create_task(socket._async_connect_internal())  # noqa: SLF001
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        await socket._async_connect_internal()  # noqa: SLF001
        assert socket.is_connecting is True
        gate["open"].set()
        await first

    asyncio.run(run())

    assert calls == 1
    assert socket.is_connecting is False


def run_closed_connections(monkeypatch: pytest.MonkeyPatch, lifetimes: list[float]) -> tuple[Websocket, list[float]]:
    """Let the server close one connection after each lifetime; return the socket and the waits in between."""
    clock = 0.0
    waits: list[float] = []
    remaining = list(lifetimes)

    async def connection(_session) -> None:
        nonlocal clock
        if not remaining:
            socket.is_stopping = True  # an intentional close sets this before the handler returns
            return
        socket.is_connecting = False
        socket.connection_state = websocket_module.STATE_CONNECTED
        clock += remaining.pop(0)

    async def sleep(seconds: float) -> None:
        nonlocal clock
        # A leftover acknowledgement must not open a second connection during the wait
        assert socket.is_connecting is True
        assert socket.connection_state == websocket_module.STATE_RECONNECTING
        waits.append(seconds)
        clock += seconds

    socket = make_socket(monkeypatch, None)
    del socket._start_websocket_handler  # noqa: SLF001 - the real one is under test
    socket._websocket_handler = connection  # noqa: SLF001
    socket._watchdog = MagicMock()  # noqa: SLF001
    socket._pingwatchdog = MagicMock()  # noqa: SLF001
    socket.component_reload_watcher = MagicMock(trigger=AsyncMock())
    monkeypatch.setattr(websocket_module.asyncio, "sleep", sleep)
    monkeypatch.setattr(websocket_module.time, "monotonic", lambda: clock)
    asyncio.run(socket._start_websocket_handler(SimpleNamespace(closed=False)))  # noqa: SLF001
    return socket, waits


def test_short_connections_back_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server that accepts and closes at once gets ever slower reconnects, up to two minutes."""
    socket, waits = run_closed_connections(monkeypatch, [1] * 6)

    assert waits == [10, 20, 40, 80, 120, 120]
    # The idle watchdog of the closed connection would end the wait early
    assert socket._watchdog.cancel.call_count == 6  # noqa: SLF001


def test_a_connection_that_lasted_resets_the_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """After a connection of a minute or more the wait is short again."""
    _, waits = run_closed_connections(monkeypatch, [1, 1, 1, 3600, 3600, 1])

    assert waits == [10, 20, 40, 10, 10, 20]


def test_an_intentional_close_does_not_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """The watchdog, the pause and the unload stop the socket first, so the loop just ends."""
    _, waits = run_closed_connections(monkeypatch, [])

    assert waits == []
