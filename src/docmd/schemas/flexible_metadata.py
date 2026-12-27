"""Flexible metadata validator (any structure, basic checks only)."""

from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, Field

logger = structlog.get_logger(__name__)

_URL_FIELDS = ("source", "source_url", "markdown_url", "markdown_path")


class FlexibleMetadata(BaseModel):
    """Validator that accepts any metadata structure (soft checks only)."""

    model_config = ConfigDict(extra="allow")

    metadata: dict[str, Any] = Field(description="Metadata dictionary")

    @classmethod
    def validate_metadata(cls, metadata: Any) -> bool:
        """Validate a metadata dict with flexible rules.

        Returns:
            ``True`` when the structure is acceptable, ``False`` otherwise.
        """
        if not isinstance(metadata, dict):
            logger.error("Metadata must be a dictionary", got=type(metadata).__name__)
            return False

        if not metadata:
            logger.warning("Metadata dictionary is empty")
            return False

        logger.debug("Metadata structure", keys=list(metadata.keys()))

        found_urls = [field for field in _URL_FIELDS if field in metadata]
        if not found_urls:
            logger.warning("No URL fields found in metadata")
        return True
