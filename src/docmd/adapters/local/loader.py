"""Local filesystem data loader adapter (implements the ``BaseDataLoader`` port)."""

import os
from collections.abc import Iterator

import structlog

from docmd.domain.errors import ConfigurationError
from docmd.ports.data_loader import BaseDataLoader

logger = structlog.get_logger(__name__)


class LocalDataLoader(BaseDataLoader):
    """Loads raw data from the local file system.

    Only responsible for reading files — no parsing, no metadata.
    """

    def __init__(self, directory: str, allowed_extensions: tuple[str, ...] | None = None) -> None:
        self.directory = os.path.abspath(directory)
        if not os.path.isdir(self.directory):
            raise ConfigurationError(f"Directory does not exist: {self.directory}")
        self._allowed_extensions = allowed_extensions
        logger.info("LocalDataLoader reading from directory", directory=self.directory)

    def list_files(self) -> Iterator[str]:
        """Lists files in the tree (``allowed_extensions=None`` → all files)."""
        allowed = self._allowed_extensions
        for root, _dirs, files in os.walk(self.directory):
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if allowed is not None and ext not in allowed:
                    continue
                yield os.path.join(root, name)

    def load_raw_data(self, file_path: str) -> bytes:
        """Loads raw file bytes from disk."""
        logger.debug("Loading raw data from disk", path=file_path)
        with open(file_path, "rb") as handle:
            return handle.read()

    def extract_domain(self, file_path: str) -> str:
        """Domain is the first folder relative to the base directory."""
        rel_path = os.path.relpath(file_path, self.directory).replace("\\", "/")
        parts = rel_path.split("/")
        if len(parts) > 1:
            return parts[0]
        return os.path.basename(self.directory) or "local"

    def get_file_size(self, file_path: str) -> int:
        """Returns the file size in bytes."""
        return os.path.getsize(file_path)

    def load_sample(self, file_path: str, num_bytes: int) -> bytes:
        """Loads the first ``num_bytes`` from a local file."""
        with open(file_path, "rb") as handle:
            return handle.read(num_bytes)

    def build_source_uri(self, file_path: str) -> str:
        """Canonical ``file://`` URI for a source path."""
        return f"file://{file_path}"
