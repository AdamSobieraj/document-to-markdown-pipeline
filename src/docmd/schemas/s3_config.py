"""S3 configuration validator."""

from pydantic import BaseModel, Field, field_validator


class S3Config(BaseModel):
    """Validated S3 connection parameters (source/destination)."""

    bucket_name: str = Field(min_length=3, max_length=63, description="S3 bucket name")
    prefix: str = Field(default="", description="S3 prefix/folder path")
    output_bucket: str | None = Field(default=None, min_length=3, max_length=63, description="Output S3 bucket name")

    @field_validator("bucket_name", "output_bucket")
    @classmethod
    def validate_bucket_name(cls, value: str | None) -> str | None:
        """Bucket names: 3-63 chars, lowercase, alnum/hyphen/dot only."""
        if value is None:
            return value

        if not value.replace("-", "").replace(".", "").isalnum():
            raise ValueError(
                f"Invalid bucket name: {value}. Must contain only alphanumeric characters, hyphens, and dots"
            )

        if value.startswith("-") or value.endswith("-"):
            raise ValueError(f"Bucket name cannot start or end with hyphen: {value}")

        return value.lower()

    @field_validator("prefix")
    @classmethod
    def validate_prefix(cls, value: str) -> str:
        """Prefixes must not start with ``/``."""
        if value and value.startswith("/"):
            raise ValueError("Prefix should not start with '/'")
        return value
