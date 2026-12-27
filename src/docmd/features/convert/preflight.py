"""Pre-flight file integrity validator.

Validates all files *before* the conversion pipeline starts:

1. file is not empty (size > 0),
2. file size under the configured limit,
3. format integrity via magic bytes (PDF / ZIP office files / UTF-8 text).

All check parameters are injected (see :class:`docmd.config.PreflightSettings`)
— this module reads no environment variables. Works for any loader implementing
the ``BaseDataLoader`` port (S3 size via HEAD, format checks via a small sample).
"""

import os
from collections.abc import Sequence

import structlog
from pydantic import BaseModel, Field

from docmd.config import PreflightSettings
from docmd.domain.errors import PreFlightValidationError
from docmd.ports.data_loader import BaseDataLoader

logger = structlog.get_logger(__name__)


class PreflightIssue(BaseModel):
    """A single validation issue found on a file."""

    file_key: str = Field(min_length=1)
    check: str = Field(description="Name of the check that failed")
    detail: str = Field(description="Human-readable detail about the failure")


class FileStructureValidator:
    """Collects issues across all files and raises one report at the end.

    Behavior (parity with the legacy validator):
        - checks run per file: empty → max size → format;
        - loader errors in individual checks are logged and skipped (non-fatal);
        - if ANY file has issues → :class:`PreFlightValidationError` with the
          full list; otherwise the pipeline proceeds.
    """

    def __init__(
        self,
        loader: BaseDataLoader,
        max_file_size_mb: int,
        *,
        settings: PreflightSettings | None = None,
    ) -> None:
        self._loader = loader
        self._max_file_size_bytes = max_file_size_mb * 1024 * 1024
        self._settings = settings or PreflightSettings()

    def validate_all(self, file_keys: Sequence[str]) -> None:
        """Validate all files; raise :class:`PreFlightValidationError` on any issue."""
        issues: list[PreflightIssue] = []
        for file_key in file_keys:
            issues.extend(self._validate_single(file_key))

        if issues:
            raise PreFlightValidationError([(i.file_key, i.check, i.detail) for i in issues])

    # ------------------------------------------------------------------
    # Per-file checks
    # ------------------------------------------------------------------

    def _validate_single(self, file_key: str) -> list[PreflightIssue]:
        issues: list[PreflightIssue] = []
        ext = os.path.splitext(file_key)[1].lower()

        issues.extend(self._check_not_empty(file_key))
        if not any(issue.check == "empty_file" for issue in issues):
            issues.extend(self._check_max_size(file_key))

        format_type = self._settings.format_checks.get(ext)
        if format_type:
            issues.extend(self._check_format(file_key, format_type))
        return issues

    def _check_not_empty(self, file_key: str) -> list[PreflightIssue]:
        try:
            size = self._loader.get_file_size(file_key)
        except Exception as exc:  # noqa: BLE001 - check must not kill validation
            logger.warning("Cannot determine file size; skipping empty-file check", file_key=file_key, error=str(exc))
            return []
        if size == 0:
            return [PreflightIssue(file_key=file_key, check="empty_file", detail="File is empty (0 bytes)")]
        return []

    def _check_max_size(self, file_key: str) -> list[PreflightIssue]:
        try:
            size = self._loader.get_file_size(file_key)
        except Exception as exc:  # noqa: BLE001 - check must not kill validation
            logger.warning("Cannot determine file size; skipping max-size check", file_key=file_key, error=str(exc))
            return []
        if size > self._max_file_size_bytes:
            return [
                PreflightIssue(
                    file_key=file_key,
                    check="file_too_large",
                    detail=(
                        f"File is {size / (1024 * 1024):.1f} MB, exceeds maximum of "
                        f"{self._max_file_size_bytes / (1024 * 1024):.0f} MB"
                    ),
                )
            ]
        return []

    def _check_format(self, file_key: str, format_type: str) -> list[PreflightIssue]:
        try:
            if format_type == "pdf":
                return self._check_pdf(file_key)
            if format_type == "zip":
                return self._check_zip(file_key)
            if format_type == "text":
                return self._check_text(file_key)
        except Exception as exc:  # noqa: BLE001 - check must not kill validation
            logger.warning("Format check error", file_key=file_key, error=str(exc))
        return []

    def _check_pdf(self, file_key: str) -> list[PreflightIssue]:
        try:
            sample = self._loader.load_sample(file_key, 4)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cannot read PDF header", file_key=file_key, error=str(exc))
            return []
        if not sample.startswith(self._settings.pdf_magic):
            return [
                PreflightIssue(
                    file_key=file_key,
                    check="invalid_format",
                    detail="File does not start with %PDF magic bytes",
                )
            ]
        return []

    def _check_zip(self, file_key: str) -> list[PreflightIssue]:
        """DOCX/XLSX/PPTX: must start with the ZIP local file header.

        The central directory lives at the end of the file, so only the
        local header is validated here; deeper corruption is caught by the parser.
        """
        try:
            sample = self._loader.load_sample(file_key, 4)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cannot read ZIP structure", file_key=file_key, error=str(exc))
            return []
        if not sample.startswith(self._settings.zip_local_header):
            return [
                PreflightIssue(
                    file_key=file_key,
                    check="invalid_format",
                    detail="File does not start with ZIP local file header (PK\\x03\\x04)",
                )
            ]
        return []

    def _check_text(self, file_key: str) -> list[PreflightIssue]:
        """Text files: sample must be decodable as UTF-8."""
        try:
            sample_size = min(self._settings.max_text_sample_bytes, self._loader.get_file_size(file_key))
            if sample_size == 0:
                return []  # already caught by the empty-file check
            sample = self._loader.load_sample(file_key, sample_size)
            sample.decode("utf-8")
        except UnicodeDecodeError:
            return [
                PreflightIssue(
                    file_key=file_key,
                    check="invalid_format",
                    detail="File contains invalid UTF-8 / ASCII characters",
                )
            ]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cannot read text content", file_key=file_key, error=str(exc))
        return []
