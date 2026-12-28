"""Tests for Gotenberg adapter retry behavior (via ``httpx.MockTransport``).

The transport is mocked at the boundary (no network), and the retry clock is
set to zero delay so the suite runs instantly. Asserts: transient (5xx) errors
are retried then succeed or raise; 4xx errors fail fast (no wasted attempts);
transport-level failures are retried and then surfaced as ``TransientError``.
"""

import httpx
import pytest

from docmd.adapters.http.gotenberg import GotenbergConverter
from docmd.config import GotenbergSettings
from docmd.domain.errors import PermanentError, TransientError
from docmd.shared.retry import RetrySettings

PDF = b"%PDF-1.4 test"
FILENAME = "raport.docx"

# Zero delays: retry is enabled (3 attempts) but the suite never actually sleeps.
RETRY = RetrySettings(max_attempts=3, base_delay_seconds=0.0, max_delay_seconds=0.0, jitter=False)


class _Responder:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        resp = self._responses[0] if self._responses else httpx.Response(500)
        if self._responses:
            self._responses = self._responses[1:]
        return resp


def _converter(responder: _Responder) -> GotenbergConverter:
    settings = GotenbergSettings(base_url="http://gotenberg.test", timeout_seconds=5.0)
    converter = GotenbergConverter(settings, retry=RETRY)
    converter._client = httpx.Client(transport=httpx.MockTransport(responder), base_url="http://gotenberg.test")
    return converter


def test_retries_5xx_then_succeeds() -> None:
    responder = _Responder([httpx.Response(500), httpx.Response(200, content=PDF)])
    converter = _converter(responder)
    out = converter.convert_to_pdf(b"PK\x03\x04", filename=FILENAME)
    assert out == PDF
    assert responder.calls == 2


def test_fails_fast_on_4xx() -> None:
    responder = _Responder([httpx.Response(400)])
    converter = _converter(responder)
    with pytest.raises(PermanentError):
        converter.convert_to_pdf(b"PK\x03\x04", filename=FILENAME)
    assert responder.calls == 1  # not retried


def test_exhausts_5xx_then_transient() -> None:
    responder = _Responder([httpx.Response(500), httpx.Response(500), httpx.Response(500)])
    converter = _converter(responder)
    with pytest.raises(TransientError):
        converter.convert_to_pdf(b"PK\x03\x04", filename=FILENAME)
    assert responder.calls == 3


def test_429_is_retried() -> None:
    responder = _Responder([httpx.Response(429), httpx.Response(200, content=PDF)])
    converter = _converter(responder)
    out = converter.convert_to_pdf(b"PK\x03\x04", filename=FILENAME)
    assert out == PDF
    assert responder.calls == 2


def test_transport_error_is_retried_then_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    calls = 0

    def counting(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return handler(request)

    settings = GotenbergSettings(base_url="http://gotenberg.test", timeout_seconds=5.0)
    converter = GotenbergConverter(settings, retry=RETRY)
    converter._client = httpx.Client(transport=httpx.MockTransport(counting), base_url="http://gotenberg.test")
    with pytest.raises(TransientError):
        converter.convert_to_pdf(b"PK\x03\x04", filename=FILENAME)
    assert calls == 3
