"""The fork is read-only: nothing in Home Assistant can send a command to the car."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.mbapi2020 import async_setup
from custom_components.mbapi2020.const import DOMAIN, MERCEDESME_COMPONENTS, REGION_EUROPE, SENSORS
from custom_components.mbapi2020.proto import client_pb2
from custom_components.mbapi2020.webapi import WebApi
from custom_components.mbapi2020.websocket import Websocket
from homeassistant.const import Platform
from homeassistant.exceptions import HomeAssistantError

from .conftest import make_client
from .fixtures.build import SYNTH_VIN


def test_only_reading_platforms_are_loaded() -> None:
    """No lock, button, cover, number or switch entity exists; the lock state stays a sensor."""
    assert set(MERCEDESME_COMPONENTS) == {Platform.SENSOR, Platform.BINARY_SENSOR, Platform.DEVICE_TRACKER}
    assert "lock" in SENSORS


def test_setup_registers_no_services() -> None:
    """The setup of the integration registers no service at all."""
    services = MagicMock()
    hass = SimpleNamespace(data={}, services=services)

    assert asyncio.run(async_setup(hass, {})) is True

    assert hass.data == {DOMAIN: {}}
    services.async_register.assert_not_called()


def test_a_car_command_is_refused_before_the_websocket() -> None:
    """execute_car_command raises and hands nothing to the websocket."""
    client = make_client()
    client.websocket = SimpleNamespace(connection_state="connected", call=AsyncMock())
    message = client_pb2.ClientMessage()
    message.commandRequest.vin = SYNTH_VIN

    with pytest.raises(HomeAssistantError, match="read-only"):
        asyncio.run(client.execute_car_command(message))

    client.websocket.call.assert_not_called()


def test_a_route_is_refused_before_the_request() -> None:
    """send_route_to_car, which bypasses the websocket, raises and requests nothing."""
    webapi = WebApi(MagicMock(), MagicMock(), MagicMock(), REGION_EUROPE, MagicMock())
    webapi._request = AsyncMock()  # noqa: SLF001

    with pytest.raises(HomeAssistantError, match="read-only"):
        asyncio.run(webapi.send_route_to_car(SYNTH_VIN, "Home", 1.0, 2.0, "City", "1000", "Street"))

    webapi._request.assert_not_called()  # noqa: SLF001


def test_acknowledgements_still_go_out() -> None:
    """The acknowledgement of a push message is no command and is still sent."""
    socket = Websocket.__new__(Websocket)  # bypass __init__: no hass, no session, no network
    socket._unloaded = False  # noqa: SLF001
    socket.is_stopping = False
    socket._connection = SimpleNamespace(closed=False, send_bytes=AsyncMock())  # noqa: SLF001

    asyncio.run(socket.call(b"ack"))

    socket._connection.send_bytes.assert_awaited_once_with(b"ack")  # noqa: SLF001
