"""S3 data saver adapter (implements the ``BaseDataSaver`` port)."""

import json
import os
from typing import Any

import structlog

from docmd.adapters.s3.client import S3Client
from docmd.ports.data_saver import BaseDataSaver

logger = structlog.get_logger(__name__)


def build_s3_url(*, bucket: str, key: str, endpoint_url: str | None = None, region: str | None = None) -> str:
    """Build a public object URL for an S3 key.

    A self-hosted endpoint (e.g. MinIO) uses path style. AWS uses
    virtual-host style keyed off the region; ``us-east-1`` and a missing
    region both fall back to the legacy global host. Pure logic — no I/O.
    """
    if endpoint_url:
        return f"{endpoint_url.rstrip('/')}/{bucket}/{key}"
    if region and region != "us-east-1":
        return f"https://{bucket}.s3.{region}.amazonaws.com/{key}"
    return f"https://{bucket}.s3.amazonaws.com/{key}"


class S3DataSaver(BaseDataSaver):
    """Saves markdown files to S3.

    Only responsible for writing files — no parsing, no metadata building.
    """

    def __init__(
        self,
        bucket_name: str,
        *,
        s3_client: S3Client,
        endpoint_url: str | None = None,
        region: str | None = None,
    ) -> None:
        self.bucket_name = bucket_name
        self._client = s3_client
        self._endpoint_url = endpoint_url
        self._region = region

    def save_markdown(self, source_key: str, markdown_content: str) -> str:
        """Saves markdown to a folder with the ``_markdown`` suffix.

        E.g. ``technical/ISO20022/file.pdf`` → ``technical/ISO20022_markdown/file.md``.
        """
        markdown_key = self._build_markdown_key(source_key)
        self._client.upload_bytes(
            bucket_name=self.bucket_name,
            key=markdown_key,
            data=markdown_content.encode("utf-8"),
            content_type="text/markdown",
        )
        logger.info("Saved markdown to S3", key=f"s3://{self.bucket_name}/{markdown_key}")
        return markdown_key

    def save_metadata(self, source_key: str, metadata: dict[str, Any]) -> str:
        """Saves metadata as JSON next to the markdown file."""
        metadata_key = self._build_metadata_key(source_key)
        metadata_bytes = json.dumps(metadata, indent=2, ensure_ascii=False).encode("utf-8")
        self._client.upload_bytes(
            bucket_name=self.bucket_name,
            key=metadata_key,
            data=metadata_bytes,
            content_type="application/json",
        )
        logger.info("Saved metadata to S3", key=f"s3://{self.bucket_name}/{metadata_key}")
        return metadata_key

    def get_markdown_url(self, markdown_key: str) -> str:
        """Generates a public S3 URL for the markdown file."""
        return build_s3_url(
            bucket=self.bucket_name,
            key=markdown_key,
            endpoint_url=self._endpoint_url,
            region=self._region,
        )

    def output_exists(self, source_key: str) -> bool:
        """True when both the markdown and the metadata objects already exist."""
        return self._client.key_exists(
            self.bucket_name, self._build_markdown_key(source_key)
        ) and self._client.key_exists(self.bucket_name, self._build_metadata_key(source_key))

    @staticmethod
    def _markdown_dir(source_key: str) -> str:
        s3_dir = os.path.dirname(source_key)
        return f"{s3_dir}_markdown" if s3_dir else "root_markdown"

    def _build_markdown_key(self, source_key: str) -> str:
        filename = os.path.splitext(os.path.basename(source_key))[0]
        return f"{self._markdown_dir(source_key)}/{filename}.md"

    def _build_metadata_key(self, source_key: str) -> str:
        filename = os.path.splitext(os.path.basename(source_key))[0]
        return f"{self._markdown_dir(source_key)}/{filename}_metadata.json"
