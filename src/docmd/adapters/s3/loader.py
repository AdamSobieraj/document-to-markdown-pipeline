"""S3 data loader adapter (implements the ``BaseDataLoader`` port)."""

import os
from collections.abc import Iterator

import structlog

from docmd.adapters.s3.client import S3Client
from docmd.ports.data_loader import BaseDataLoader

logger = structlog.get_logger(__name__)


class S3DataLoader(BaseDataLoader):
    """Loads raw data from S3/MinIO.

    Only responsible for reading files — no parsing, no metadata.
    The :class:`S3Client` is injected (built once in the composition root).
    """

    def __init__(
        self,
        bucket_name: str,
        prefix: str = "",
        *,
        s3_client: S3Client,
        allowed_extensions: tuple[str, ...] | None = None,
    ) -> None:
        self.bucket_name = bucket_name

        clean_prefix = prefix.strip() if prefix else ""
        if clean_prefix:
            self.prefix = f"{clean_prefix}/" if not clean_prefix.endswith("/") else clean_prefix
            logger.info("S3DataLoader: folder filter set", prefix=self.prefix)
        else:
            self.prefix = ""
            logger.warning("!!! No prefix specified — the ENTIRE bucket will be processed !!!")

        self._client = s3_client
        # Lowercased for case-insensitive comparison against S3 key extensions.
        self._allowed_extensions = frozenset(ext.lower() for ext in allowed_extensions) if allowed_extensions else None

    def list_files(self) -> Iterator[str]:
        """Lists files in the bucket under the configured prefix.

        When ``allowed_extensions`` is set, only keys whose extension matches
        (case-insensitively) are yielded; otherwise every key is returned.
        """
        allowed = self._allowed_extensions
        for key in self._client.list_objects(self.bucket_name, self.prefix):
            if allowed is None or os.path.splitext(key)[1].lower() in allowed:
                yield key

    def load_raw_data(self, file_key: str) -> bytes:
        """Loads raw file bytes from S3."""
        logger.debug("Loading raw data from S3", key=file_key)
        return self._client.download_bytes(self.bucket_name, file_key)

    def extract_domain(self, file_key: str) -> str:
        """Extracts the top-level folder from the key.

        E.g. ``technical/ISO20022/file.pdf`` → ``technical``.
        """
        parts = file_key.lstrip("/").split("/")
        return parts[0] if len(parts) > 1 else "general"

    def get_file_size(self, file_key: str) -> int:
        """Returns the file size in bytes via an S3 HEAD request."""
        logger.debug("Getting file size from S3", key=file_key)
        return self._client.get_file_size(self.bucket_name, file_key)

    def load_sample(self, file_key: str, num_bytes: int) -> bytes:
        """Loads the first ``num_bytes`` using an S3 Range request."""
        logger.debug("Loading sample from S3", key=file_key, num_bytes=num_bytes)
        return self._client.download_bytes_range(self.bucket_name, file_key, 0, max(num_bytes - 1, 0))

    def build_source_uri(self, file_key: str) -> str:
        """Canonical ``s3://`` URI for a source key."""
        return f"s3://{self.bucket_name}/{file_key}"
