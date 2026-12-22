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


@pytest.mark.parametrize(
    ("first", "error"),
    [("GOTO_SOMETHING_NEW", MBAuthError), ("GOTO_LOGIN_LEGAL_TEXTS", MBLegalTermsError)],
)
def test_an_unexpected_login_result_is_reported_without_its_token(
    first: str, error: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    """The error names the result and the keys, never the pre-login token next to them."""
    oauth = Oauth(MagicMock(), MagicMock(), REGION_EUROPE, None, MagicMock())
    oauth._get_authorization_resume = AsyncMock(return_value="/resume")  # noqa: SLF001
    oauth._send_user_agent_info = AsyncMock()  # noqa: SLF001
    oauth._submit_username = AsyncMock()  # noqa: SLF001
    oauth._submit_password = AsyncMock(return_value={"result": first, "token": "secret-token"})  # noqa: SLF001
    oauth._submit_legal_consent = AsyncMock(  # noqa: SLF001
        return_value={"result": "GOTO_ELSEWHERE", "token": "secret-token"}
    )

    with (
        patch("custom_components.mbapi2020.oauth.async_create_clientsession"),
        patch("custom_components.mbapi2020.oauth.aiohttp.CookieJar"),
        caplog.at_level(logging.DEBUG),
        pytest.raises(error, match="GOTO_") as raised,
    ):
        asyncio.run(oauth.async_login_new("test@example.invalid", "test-password"))

    assert "secret-token" not in str(raised.value)
    assert "secret-token" not in caplog.text
    assert "'token'" in str(raised.value)
