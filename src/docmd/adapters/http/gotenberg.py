"""Gotenberg converter adapter (outbound HTTP to the Gotenberg service).

The only place in the codebase that talks to Gotenberg. Uses ``httpx`` — the
fixed-stack outbound HTTP client. Gotenberg is stateless and converts office
documents via ``POST /forms/libreoffice/convert`` (LibreOffice under the hood,
so both ``.docx`` and ``.odt`` are supported). Endpoint settings are injected
from :mod:`docmd.config`; transport / HTTP / non-PDF failures are translated
into domain errors at this boundary.
"""

import httpx
import structlog

from docmd.config import GotenbergSettings
from docmd.domain.errors import ConfigurationError, PermanentError, TransientError
from docmd.ports.converter import OfficeToPdfConverter
from docmd.shared.retry import RetrySettings, call_with_retry

logger = structlog.get_logger(__name__)

_LIBREOFFICE_PATH = "/forms/libreoffice/convert"

#: MIME types used when posting office files (Gotenberg also sniffs, but a
#: correct Content-Type avoids ambiguous dispatch).
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_ODT_MIME = "application/vnd.oasis.opendocument.text"
_DEFAULT_MIME = "application/octet-stream"


def _mime_for(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".docx"):
        return _DOCX_MIME
    if lower.endswith(".odt"):
        return _ODT_MIME
    return _DEFAULT_MIME


class GotenbergConverter(OfficeToPdfConverter):
    """Converts office documents to PDF through a running Gotenberg service."""

    def __init__(self, settings: GotenbergSettings, *, retry: RetrySettings | None = None) -> None:
        if not settings.base_url:
            raise ConfigurationError("Gotenberg not configured (set GOTENBERG_BASE_URL)")
        headers = {"X-Gotenberg-API-Key": settings.api_key} if settings.api_key else None
        self._client = httpx.Client(
            base_url=settings.base_url.rstrip("/"),
            timeout=settings.timeout_seconds,
            headers=headers,
        )
        self._retry = retry if retry is not None else RetrySettings()
        logger.info(
            "GotenbergConverter initialized",
            base_url=settings.base_url,
            max_attempts=self._retry.max_attempts,
        )

    def _post_once(self, data: bytes, *, filename: str) -> bytes:
        """A single conversion attempt; raises domain errors (no retry here).

        Transport / timeout and 5xx failures are :class:`TransientError`
        (retryable); 4xx client errors are :class:`PermanentError` (not worth
        retrying). A non-PDF body is treated as transient (ambiguous).
        """
        try:
            response = self._client.post(
                _LIBREOFFICE_PATH,
                files={"files": (filename, data, _mime_for(filename))},
            )
        except httpx.HTTPError as exc:
            logger.debug("Gotenberg request failed", filename=filename, error=str(exc))
            raise TransientError(f"Gotenberg request failed: {exc}") from exc

        status = response.status_code
        if status >= 400:
            if 400 <= status < 500 and status != 429:
                logger.debug("Gotenberg rejected the conversion", filename=filename, status=status)
                raise PermanentError(f"Gotenberg rejected the conversion: HTTP {status}")
            logger.debug("Gotenberg server error", filename=filename, status=status)
            raise TransientError(f"Gotenberg conversion failed: HTTP {status}")

        body = response.content
        if not body.startswith(b"%PDF"):
            logger.debug("Gotenberg returned a non-PDF body", filename=filename, size=len(body))
            raise TransientError("Gotenberg returned a non-PDF response")
        return body

    def _log_retry(self, attempt: int, exc: BaseException, delay: float) -> None:
        logger.warning(
            "Retrying Gotenberg conversion",
            attempt=attempt + 1,
            delay_seconds=round(delay, 3),
            error=str(exc),
        )

    def convert_to_pdf(self, data: bytes, *, filename: str) -> bytes:
        return call_with_retry(
            lambda: self._post_once(data, filename=filename),
            settings=self._retry,
            retryable=lambda exc: isinstance(exc, TransientError),
            on_retry=self._log_retry,
        )
