"""Local filesystem configuration validator."""

from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class LocalConfig(BaseModel):
    """Validated local directory parameters (source/destination)."""

    directory: str = Field(min_length=1, description="Local directory path")
    output_directory: str | None = Field(default=None, description="Output directory path")

    @field_validator("directory", "output_directory")
    @classmethod
    def validate_directory(cls, value: str | None) -> str | None:
        """Directory paths must be resolvable."""
        if value is None:
            return value
        try:
            Path(value).resolve()
        except OSError as exc:
            raise ValueError(f"Invalid directory path: {value}. Error: {exc}") from exc
        return str(Path(value))
