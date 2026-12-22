"""A failing geofencing request costs neither the other entities nor the setup."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.mbapi2020 import async_setup_entry
from custom_components.mbapi2020.car import Car
from custom_components.mbapi2020.client import GEOFENCING_MAX_RETRIES, Client
from custom_components.mbapi2020.errors import MBAuthError, MBAuthTemporaryError

from .conftest import make_client
from .fixtures.build import SYNTH_VIN


def _client(answer) -> Client:
    client = make_client()
    client.websocket = None
    client.cars[SYNTH_VIN] = Car(SYNTH_VIN)
    client.webapi = SimpleNamespace(get_car_geofencing_violations=AsyncMock(return_value=answer))
    return client


@pytest.mark.parametrize("answer", [{"code": "404", "errors": []}, [], None, ["unexpected"]])
def test_an_answer_without_violations_is_counted_and_then_not_asked_again(answer) -> None:
    """The error body is a dict, which used to raise a KeyError on every poll."""
    client = _client(answer)

    for _ in range(GEOFENCING_MAX_RETRIES + 3):
        asyncio.run(client.update_poll_states(SYNTH_VIN))

    assert client.cars[SYNTH_VIN].has_geofencing is False
    assert client.webapi.get_car_geofencing_violations.await_count == GEOFENCING_MAX_RETRIES + 1


@pytest.mark.parametrize(("snapshot", "zone"), [({"name": "Home"}, "Home"), (None, None)])
def test_the_last_violation_is_read(snapshot, zone) -> None:
    """The newest entry is the last one; its snapshot can be missing."""
    client = _client([{"type": "ENTER", "time": 1}, {"type": "LEAVE", "time": 2, "snapshot": snapshot}])

    asyncio.run(client.update_poll_states(SYNTH_VIN))

    events = client.cars[SYNTH_VIN].geofence_events
    assert (events.last_event_type.value, events.last_event_timestamp.value) == ("LEAVE", 2)
    assert events.last_event_zone.value == zone


def _setup_with_failing_fallback(error: Exception) -> tuple[SimpleNamespace, list]:
    """Run the entry setup without websocket data, with a REST fallback that raises; return what came out."""
    websocket = SimpleNamespace(
        account_blocked=False,
        async_stop=AsyncMock(),
        component_reload_watcher=MagicMock(),
        ha_stop_handler=None,
        _unloaded=False,
    )
    client = MagicMock(
        cars={SYNTH_VIN: Car(SYNTH_VIN)},
        websocket=websocket,
        set_rlock_mode=AsyncMock(),
        update_poll_states=AsyncMock(side_effect=error),
    )
    client.oauth.async_get_cached_token = AsyncMock(return_value={"access_token": "t"})
    client.webapi.get_config = AsyncMock(return_value={})
    client.webapi.get_user_info = AsyncMock(return_value={"assignedVehicles": [], "fleets": []})
    coordinator = SimpleNamespace(
        client=client,
        ws_pause=None,
        ws_connect=AsyncMock(),
        async_config_entry_first_refresh=AsyncMock(),
        async_forward_platforms=AsyncMock(),
    )
    entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    raised: list = []

    async def run() -> None:
        coordinator.dataload_complete = asyncio.Event()
        hass = MagicMock(data={}, loop=asyncio.get_running_loop())
        try:
            await async_setup_entry(hass, entry)
        except Exception as err:  # noqa: BLE001 - the test looks at it
            raised.append(err)

    with (
        patch("custom_components.mbapi2020.MBAPI2020DataUpdateCoordinator", return_value=coordinator),
        patch("custom_components.mbapi2020.registered_vins", return_value={}),
        patch("custom_components.mbapi2020.async_manage_vehicle_unassigned_issues"),
        patch("custom_components.mbapi2020.INITIAL_DATALOAD_TIMEOUT", 0),
    ):
        asyncio.run(run())
    return coordinator, raised


def test_a_temporary_error_of_the_fallback_does_not_fail_the_setup() -> None:
    """The websocket is running and delivers the data; a new setup would cost another handshake."""
    coordinator, raised = _setup_with_failing_fallback(MBAuthTemporaryError("HTTP 503"))

    assert raised == []
    coordinator.async_forward_platforms.assert_awaited_once()
    coordinator.client.websocket.async_stop.assert_not_awaited()


def test_a_setup_that_fails_late_stops_the_websocket() -> None:
    """Home Assistant does not unload a failed entry, so the task would keep running next to the next one."""
    coordinator, raised = _setup_with_failing_fallback(MBAuthError("rejected"))

    assert [type(err) for err in raised] == [MBAuthError]
    websocket = coordinator.client.websocket
    websocket.async_stop.assert_awaited_once()
    websocket.component_reload_watcher.cancel.assert_called_once()
    assert websocket._unloaded is True  # noqa: SLF001
