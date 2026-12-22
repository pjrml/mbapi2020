"""One undecodable frame is dropped; the messages after it are still processed."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import MagicMock

import pytest

from custom_components.mbapi2020.websocket import Websocket

from .fixtures.build import build_vehicle_status_updates

# Field 1, length-delimited, 5 bytes announced and 2 sent
BROKEN = b"\x0a\x05\xca\xfe"


@pytest.mark.parametrize("broken", [BROKEN, "text"])
def test_a_broken_frame_does_not_stop_the_queue(broken, caplog: pytest.LogCaptureFixture) -> None:
    """The error is logged without the payload, which can hold the VIN and the position."""
    received: list[str] = []

    async def run() -> None:
        socket = Websocket(MagicMock(), MagicMock(_config_entry=None), "Europe")
        socket._on_data_received = lambda message: received.append(message.WhichOneof("msg"))  # noqa: SLF001
        for data in (broken, build_vehicle_status_updates().SerializeToString(), socket._queue_shutdown_sentinel):  # noqa: SLF001
            socket._queue.put_nowait(data)  # noqa: SLF001
        await socket._queue_handler()  # noqa: SLF001
        await asyncio.wait_for(socket._queue.join(), 1)  # noqa: SLF001

    with caplog.at_level(logging.DEBUG):
        asyncio.run(run())

    assert received == ["vehicle_status_updates"]
    errors = [record.getMessage() for record in caplog.records if record.levelno > logging.DEBUG]
    assert any("could not decode" in error for error in errors)
    assert not any(str(broken) in error for error in errors)
