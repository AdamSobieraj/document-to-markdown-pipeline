"""File metadata validator (flexible — tolerates builder variations)."""

from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

logger = structlog.get_logger(__name__)

_VALID_URL_PREFIXES = ("s3://", "file://", "http://", "https://")


class FileMetadata(BaseModel):
    """Validation model for file metadata produced by the pipeline."""

    model_config = ConfigDict(extra="allow")

    # Core fields.
    file_key: str | None = Field(default=None, min_length=1)
    domain: str | None = Field(default=None, min_length=1)
    source_url: str | None = Field(default=None, min_length=1)
    storage_type: Literal["s3", "local"] | None = None
    markdown_path: str | None = Field(default=None, min_length=1)
    markdown_url: str | None = Field(default=None, min_length=1)

    # Alternative field names (compat).
    source: str | None = Field(default=None, min_length=1)

    # Optional extras.
    file_size: int | None = Field(default=None, ge=0)
    created_at: str | None = None
    file_name: str | None = None
    file_type: str | None = None

    @field_validator("source_url", "markdown_url", "source")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        """Warn (not fail) when a URL does not use a known protocol."""
        if value is None:
            return value
        if not value.startswith(_VALID_URL_PREFIXES):
            logger.warning(
                "URL does not start with a standard protocol",
                url=value,
                expected=list(_VALID_URL_PREFIXES),
            )
        return value

    @model_validator(mode="after")
    def validate_has_some_required_fields(self) -> FileMetadata:
        """Soft validation — warn when identifier or markdown location is missing."""
        if not (self.file_key or self.source or self.source_url):
            logger.warning("Metadata missing file identifier (file_key, source, or source_url)")
        if not (self.markdown_path or self.markdown_url):
            logger.warning("Metadata missing markdown location (markdown_path or markdown_url)")
        return self
