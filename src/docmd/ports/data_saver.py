"""Data saver port (hexagonal boundary).

Implementations: ``adapters/local/saver.py`` (filesystem),
``adapters/s3/saver.py`` (S3/MinIO), and in-memory fakes in ``tests/fakes``.
"""

from abc import ABC, abstractmethod
from typing import Any


class BaseDataSaver(ABC):
    """Interface for saving markdown data to different destinations.

    Responsible ONLY for writing files — no parsing, no metadata building.
    """

    @abstractmethod
    def save_markdown(self, source_key: str, markdown_content: str) -> str:
        """Saves markdown content; returns the stored key/path."""

    @abstractmethod
    def save_metadata(self, source_key: str, metadata: dict[str, Any]) -> str:
        """Saves metadata as JSON; returns the stored key/path."""

    @abstractmethod
    def get_markdown_url(self, markdown_key: str) -> str:
        """Generates a public URL for a stored markdown file."""

    @abstractmethod
    def output_exists(self, source_key: str) -> bool:
        """True when a **complete** output (markdown + metadata) for ``source_key``
        is already present in the destination.

        Used for idempotent re-runs (skip-if-exists). Implementations must check
        the *same* keys that ``save_markdown`` / ``save_metadata`` write for
        ``source_key``, so the existence check and the write never diverge.
        """
