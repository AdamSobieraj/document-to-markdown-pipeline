"""S3 source artifact store adapter (implements ``SourceArtifactStore``)."""

import posixpath

import structlog

from docmd.adapters.s3.client import S3Client
from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.source_store import SourceArtifactStore

logger = structlog.get_logger(__name__)


def _build_converted_key(source_key: str) -> str:
    """``dir/raport.docx`` → ``dir/pdfconvert_raport.pdf`` (POSIX object keys)."""
    dirname = posixpath.dirname(source_key)
    basename = posixpath.basename(source_key)
    stem = posixpath.splitext(basename)[0]
    name = f"{PDF_CONVERT_PREFIX}{stem}.pdf"
    return f"{dirname}/{name}" if dirname else name


class S3SourceArtifactStore(SourceArtifactStore):
    """Stores converted PDFs back into the source bucket, next to the original."""

    def __init__(self, bucket_name: str, *, s3_client: S3Client) -> None:
        self._bucket = bucket_name
        self._client = s3_client

    def save_converted_pdf(self, source_key: str, data: bytes) -> str:
        new_key = _build_converted_key(source_key)
        self._client.upload_bytes(self._bucket, new_key, data, content_type="application/pdf")
        logger.info("Saved converted PDF to S3", key=f"s3://{self._bucket}/{new_key}")
        return new_key

    def converted_key_for(self, source_key: str) -> str:
        return _build_converted_key(source_key)

    def delete_converted_pdf(self, source_key: str) -> None:
        key = _build_converted_key(source_key)
        self._client.delete_object(self._bucket, key)
        logger.info("Deleted converted PDF from S3", key=f"s3://{self._bucket}/{key}")
