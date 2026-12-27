"""Data loader port (hexagonal boundary).

Implementations: ``adapters/local/loader.py`` (filesystem),
``adapters/s3/loader.py`` (S3/MinIO), and in-memory fakes in ``tests/fakes``.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterator


class BaseDataLoader(ABC):
    """Interface for loading raw data from different sources.

    Responsible ONLY for reading files and listing them — no parsing,
    no metadata, no business logic.
    """

    @abstractmethod
    def list_files(self) -> Iterator[str]:
        """Yields file keys/paths available in the source."""

    @abstractmethod
    def load_raw_data(self, file_key: str) -> bytes:
        """Loads raw file data as bytes."""

    @abstractmethod
    def extract_domain(self, file_key: str) -> str:
        """Extracts the domain (main folder) from a file key."""

    @abstractmethod
    def get_file_size(self, file_key: str) -> int:
        """Returns the file size in bytes without downloading the content."""

    @abstractmethod
    def load_sample(self, file_key: str, num_bytes: int) -> bytes:
        """Returns the first ``num_bytes`` of the file (fewer if the file is smaller)."""

    @abstractmethod
    def build_source_uri(self, file_key: str) -> str:
        """Returns the canonical URI for a source file (``s3://`` / ``file://``)."""
