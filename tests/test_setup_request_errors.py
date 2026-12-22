"""An error answer of the REST API is not taken for data during the entry setup."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.mbapi2020 import _setup_car, async_setup_entry
from custom_components.mbapi2020.const import REGION_EUROPE
from custom_components.mbapi2020.errors import RequestError
from custom_components.mbapi2020.webapi import WebApi
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError, ConfigEntryNotReady

from .fixtures.build import SYNTH_VIN
from .test_oauth_timeout import make_context, make_error_context, make_session

ERROR_BODY = {"code": "x", "errors": []}


def answer(status: int, payload: dict) -> MagicMock:
    """Return a REST answer; an error carries its JSON body like the real endpoint."""
    if status < 400:
        return make_context(payload)
    context = make_error_context(status, json.dumps(payload))
    context.__aenter__.return_value.json = AsyncMock(return_value=payload)
    return context


def make_webapi(*answers: MagicMock) -> WebApi:
    """Return the real REST client on top of prepared answers."""
    session = make_session()
    session.request.side_effect = list(answers)
    oauth = SimpleNamespace(async_get_cached_token=AsyncMock(return_value={"access_token": "t"}))
    return WebApi(MagicMock(), oauth, session, REGION_EUROPE, MagicMock(async_refresh=AsyncMock()))


def run_setup(webapi: WebApi) -> None:
    """Run the entry setup up to the point where the cars are known."""
    client = SimpleNamespace(
        oauth=webapi._oauth,  # noqa: SLF001
        webapi=webapi,
        set_rlock_mode=AsyncMock(),
        write_debug_json_output=MagicMock(),
        cars={},
    )
    coordinator = SimpleNamespace(client=client, async_config_entry_first_refresh=AsyncMock())
    hass = MagicMock(data={})
    entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    with (
        patch("custom_components.mbapi2020.MBAPI2020DataUpdateCoordinator", return_value=coordinator),
        patch("custom_components.mbapi2020.registered_vins", return_value={}),
    ):
        asyncio.run(async_setup_entry(hass, entry))


@pytest.mark.parametrize(
    ("status", "expected"),
    [(400, ConfigEntryNotReady), (403, ConfigEntryNotReady), (429, ConfigEntryNotReady), (401, ConfigEntryAuthFailed)],
)
def test_a_failed_vehicle_list_is_no_empty_account(status: int, expected: type[Exception]) -> None:
    """Home Assistant retries the setup, or asks for a new login after a 401."""
    with pytest.raises(expected):
        run_setup(make_webapi(answer(200, {}), answer(status, ERROR_BODY)))


def test_an_account_without_cars_still_fails_for_good() -> None:
    """A real answer without cars is no reason to ask again."""
    with pytest.raises(ConfigEntryError):
        run_setup(make_webapi(answer(200, {}), answer(200, {"assignedVehicles": [], "fleets": []})))


def test_failed_capabilities_stay_unknown_and_do_not_fail_the_setup() -> None:
    """The car is added; the error body is neither its capabilities nor its features."""
    webapi = make_webapi(answer(401, ERROR_BODY), answer(429, ERROR_BODY))
    client = SimpleNamespace(webapi=webapi, write_debug_json_output=MagicMock(), cars={})
    entry = SimpleNamespace(options={})

    asyncio.run(_setup_car(MagicMock(), SimpleNamespace(client=client), entry, {"vin": SYNTH_VIN}, {}))

    assert client.cars[SYNTH_VIN].capabilities is None
    assert client.cars[SYNTH_VIN].features == {}


def test_other_requests_still_return_the_error_body() -> None:
    """Callers that tell an error body from data themselves see no change."""
    webapi = make_webapi(answer(404, ERROR_BODY), answer(404, ERROR_BODY))

    assert asyncio.run(webapi.get_charging_transactions(2026, 12)) == ERROR_BODY
    with pytest.raises(RequestError):
        asyncio.run(webapi.get_user_info())
