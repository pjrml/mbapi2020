"""The ignition is recognized as on in both message formats; it keeps the websocket open while driving."""

from __future__ import annotations

import pytest

from custom_components.mbapi2020.proto import vehicle_events_pb2

from .conftest import make_client
from .fixtures.build import SYNTH_VIN, roundtrip

LOCK, OFF, ACCESSORY, ON, START = 0, 1, 2, 4, 5
STATES = [(LOCK, False), (OFF, False), (ACCESSORY, False), (ON, True), (START, False)]


@pytest.mark.parametrize(("state", "expected"), STATES)
def test_vep_ignition_state(state: int, expected: bool) -> None:
    """VEP carries the number as int_value, which arrives as text."""
    message = vehicle_events_pb2.PushMessage()
    update = message.vepUpdates.updates[SYNTH_VIN]
    update.vin = SYNTH_VIN
    update.attributes["ignitionstate"].int_value = state
    client = make_client()

    client._process_vep_updates(roundtrip(message))

    assert client.ignition_states == {SYNTH_VIN: expected}


@pytest.mark.parametrize(("state", "expected"), STATES)
def test_vsu_ignition_state(state: int, expected: bool) -> None:
    """VSU carries an enum, which the normalization turns into an int."""
    message = vehicle_events_pb2.PushMessage()
    update = message.vehicle_status_updates.vehicle_status_updates[SYNTH_VIN]
    update.fin_or_vin = SYNTH_VIN
    update.ignitionstate.metadata.timestamp.seconds = 1791895944
    update.ignitionstate.value = state
    client = make_client()

    client._process_vehicle_status_updates(roundtrip(message))

    assert client.ignition_states == {SYNTH_VIN: expected}
