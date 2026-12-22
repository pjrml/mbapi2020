"""A value the car did not send, or sent as invalid, is unknown and not the state behind a 0."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.mbapi2020.binary_sensor import MercedesMEBinarySensor
from custom_components.mbapi2020.car import CarAttribute
from custom_components.mbapi2020.client import Client
from custom_components.mbapi2020.const import LOCKS, SENSORS, BinarySensors
from custom_components.mbapi2020.lock import MercedesMELock
from custom_components.mbapi2020.proto import vehicle_events_pb2
from custom_components.mbapi2020.sensor import MercedesMESensor
from homeassistant.const import STATE_UNKNOWN

from .conftest import make_client
from .fixtures.build import SYNTH_VIN, build_vehicle_status_updates, roundtrip

NOT_RECEIVED, INVALID, NOT_AVAILABLE = 1, 3, 4
STATUSES = [NOT_RECEIVED, INVALID, NOT_AVAILABLE]


def _entity(entity_class, configs: dict, name: str, client: Client):
    coordinator = SimpleNamespace(hass=None, client=client, config_entry=client.config_entry, last_update_success=True)
    entity = entity_class(internal_name=name, config=configs[name], vin=SYNTH_VIN, coordinator=coordinator)
    entity._state = entity._get_car_value(entity._feature_name, entity._object_name, entity._attrib_name, "error")
    return entity


def _states(client: Client) -> dict:
    """Return what Home Assistant shows for the lock, a window, a flipped and a plain binary sensor."""
    names = ("windowStatusOverall", "chargeflapacstatus", "parkbrakestatus")
    states = {name: _entity(MercedesMEBinarySensor, BinarySensors, name, client).is_on for name in names}
    states["lock"] = _entity(MercedesMESensor, SENSORS, "lock", client).state
    states["lock entity"] = _entity(MercedesMELock, LOCKS, "lock", client).is_locked
    return states


UNKNOWN = {
    "windowStatusOverall": None,
    "chargeflapacstatus": None,
    "parkbrakestatus": None,
    "lock": STATE_UNKNOWN,
    "lock entity": None,
}


def _vsu(status: int = 0, *, full_update: bool = True, **values: int):
    message = build_vehicle_status_updates()
    update = message.vehicle_status_updates.vehicle_status_updates[SYNTH_VIN]
    update.full_update = full_update
    for name in ("doorlockstatusvehicle", "window_status_overall", "charge_flap_a_c_status", "parkbrakestatus"):
        attribute = getattr(update, name)
        attribute.metadata.timestamp.seconds = 1791895944
        attribute.metadata.status = status
        attribute.value = values.get(name, 0)
    return roundtrip(message)


def _vep(status: int):
    message = vehicle_events_pb2.PushMessage()
    update = message.vepUpdates.updates[SYNTH_VIN]
    update.vin = SYNTH_VIN
    update.full_update = True
    for name in ("doorlockstatusvehicle", "windowStatusOverall", "chargeFlapACStatus", "parkbrakestatus"):
        update.attributes[name].timestamp = 1791895944
        update.attributes[name].status = status
    return roundtrip(message)


@pytest.mark.parametrize("status", STATUSES)
def test_vsu_values_that_are_not_valid_are_unknown(status: int) -> None:
    """The status decides, whatever value was shown before."""
    client = make_client()
    client._process_vehicle_status_updates(_vsu(doorlockstatusvehicle=2, window_status_overall=1))
    client._process_vehicle_status_updates(_vsu(status, full_update=False))

    assert _states(client) == UNKNOWN


@pytest.mark.parametrize("status", STATUSES)
def test_vep_values_that_are_not_valid_are_unknown(status: int) -> None:
    """The older message format carries the status as a number."""
    client = make_client()
    client._process_vep_updates(_vep(status))

    assert _states(client) == UNKNOWN


def test_a_full_update_without_the_attributes_leaves_them_unknown() -> None:
    """The placeholder for a missing attribute is a 0 with the status not available."""
    client = make_client()
    message = build_vehicle_status_updates()
    message.vehicle_status_updates.vehicle_status_updates[SYNTH_VIN].full_update = True
    client._process_vehicle_status_updates(roundtrip(message))

    assert _states(client) == UNKNOWN


def test_valid_values_are_shown_as_before() -> None:
    """A valid 0 is a real reading: proto3 leaves it out of the message."""
    client = make_client()
    client._process_vehicle_status_updates(_vsu())
    assert _states(client) == {
        "windowStatusOverall": False,
        "chargeflapacstatus": True,
        "parkbrakestatus": False,
        "lock": 0,
        "lock entity": False,
    }

    client._process_vehicle_status_updates(
        _vsu(doorlockstatusvehicle=2, window_status_overall=1, charge_flap_a_c_status=1, parkbrakestatus=1)
    )
    assert _states(client) == {
        "windowStatusOverall": True,
        "chargeflapacstatus": False,
        "parkbrakestatus": True,
        "lock": 2,
        "lock entity": True,
    }


def test_a_sensor_with_a_zero_default_keeps_it() -> None:
    """The charging power is 0, not unknown, while the car reports none."""
    client = make_client()
    client._process_vehicle_status_updates(_vsu())
    client.cars[SYNTH_VIN].electric.chargingPower = CarAttribute(0, NOT_RECEIVED, 0)

    assert _entity(MercedesMESensor, SENSORS, "chargingpowerkw", client).state == 0


@pytest.mark.parametrize(
    ("windows", "expected"),
    [
        ([("2", "VALID"), ("2", "VALID")], (True, "VALID")),
        ([("0", "VALID"), (None, 3)], (False, "VALID")),
        ([("2", "VALID"), (None, 3)], (True, "NOT_RECEIVED")),
        ([(None, 3), (None, "NOT_RECEIVED")], (True, "NOT_RECEIVED")),
    ],
)
def test_the_derived_window_status_needs_valid_windows(windows: list, expected: tuple) -> None:
    """One open window is enough for open; closed needs a valid reading of every window sent."""
    attributes = {}
    for name, (value, status) in zip(("windowstatusfrontleft", "windowstatusfrontright"), windows, strict=True):
        attributes[name] = {"status": status, "timestamp": "1"} | ({"int_value": value} if value else {})
    client = make_client()

    client._create_synthetic_window_status_overall({"attributes": attributes}, SYNTH_VIN)

    overall = attributes["windowStatusOverall"]
    assert (overall["bool_value"], overall["status"]) == expected
