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
from docmd.domain.errors import ConfigurationError, TransientError
from docmd.ports.converter import OfficeToPdfConverter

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

    def __init__(self, settings: GotenbergSettings) -> None:
        if not settings.base_url:
            raise ConfigurationError("Gotenberg not configured (set GOTENBERG_BASE_URL)")
        headers = {"X-Gotenberg-API-Key": settings.api_key} if settings.api_key else None
        self._client = httpx.Client(
            base_url=settings.base_url.rstrip("/"),
            timeout=settings.timeout_seconds,
            headers=headers,
        )
        logger.info("GotenbergConverter initialized", base_url=settings.base_url)

    def convert_to_pdf(self, data: bytes, *, filename: str) -> bytes:
        try:
            response = self._client.post(
                _LIBREOFFICE_PATH,
                files={"files": (filename, data, _mime_for(filename))},
            )
        except httpx.HTTPError as exc:
            logger.error("Gotenberg request failed", filename=filename, error=str(exc))
            raise TransientError(f"Gotenberg request failed: {exc}") from exc

        if response.status_code >= 400:
            logger.error("Gotenberg conversion failed", filename=filename, status=response.status_code)
            raise TransientError(f"Gotenberg conversion failed: HTTP {response.status_code}")

        body = response.content
        if not body.startswith(b"%PDF"):
            logger.error("Gotenberg returned a non-PDF body", filename=filename, size=len(body))
            raise TransientError("Gotenberg returned a non-PDF response")
        return body
