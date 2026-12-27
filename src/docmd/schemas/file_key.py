"""File key/path validator."""

import os

import structlog
from pydantic import BaseModel, Field, field_validator

logger = structlog.get_logger(__name__)

_INVALID_CHARS = ("\u005c", "\x00")  # backslash, null


class FileKeyValidator(BaseModel):
    """Validation model for file keys/paths (hard checks only)."""

    file_key: str = Field(min_length=1)

    @field_validator("file_key")
    @classmethod
    def validate_file_key(cls, value: str) -> str:
        """Reject empty keys and keys with invalid characters."""
        if not value.strip():
            raise ValueError("File key cannot be empty")
        for char in _INVALID_CHARS:
            if char in value:
                raise ValueError(f"File key contains invalid character: {char!r}")
        return value


def warn_unexpected_extension(file_key: str, allowed_extensions: tuple[str, ...] | None) -> None:
    """Log a warning when the extension is not in the allow-list (non-fatal)."""
    ext = os.path.splitext(file_key)[1].lower()
    if ext and allowed_extensions is not None and ext not in allowed_extensions:
        logger.warning("File has unusual extension", file_key=file_key, extension=ext)
