"""No VIN of a request URL and no pre-login token may reach the log."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.mbapi2020.const import REGION_EUROPE
from custom_components.mbapi2020.errors import MBAuthError, MBLegalTermsError
from custom_components.mbapi2020.oauth import Oauth
from custom_components.mbapi2020.webapi import WebApi

from .fixtures.build import SYNTH_VIN

MASKED_VIN = "W1NKM5BB6VUXXXXXX"


@pytest.mark.parametrize("ignore_errors", [False, True])
@pytest.mark.parametrize("body", ["", '{"code": "x", "errors": []}', f"no access to {SYNTH_VIN}"])
def test_a_failed_request_is_logged_with_a_masked_vin(
    body: str, ignore_errors: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """The VIN is a path segment of most URLs, and an error body can repeat it."""
    response = SimpleNamespace(status=429, text=AsyncMock(return_value=body))
    url = f"https://example.invalid/v1/vehicle/{SYNTH_VIN}/capabilities"

    with caplog.at_level(logging.INFO):
        asyncio.run(WebApi._log_error_response(url, response, ignore_errors))  # noqa: SLF001

    assert SYNTH_VIN not in caplog.text
    assert f"/v1/vehicle/{MASKED_VIN}/capabilities - 429" in caplog.text
