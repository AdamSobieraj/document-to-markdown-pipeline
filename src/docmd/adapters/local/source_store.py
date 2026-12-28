"""Local-filesystem source artifact store (implements ``SourceArtifactStore``)."""

import os

import structlog

from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.source_store import SourceArtifactStore

logger = structlog.get_logger(__name__)


class LocalSourceArtifactStore(SourceArtifactStore):
    """Stores converted PDFs back into the source directory, next to the original."""

    def save_converted_pdf(self, source_key: str, data: bytes) -> str:
        dirname = os.path.dirname(source_key)
        stem = os.path.splitext(os.path.basename(source_key))[0]
        new_path = os.path.join(dirname, f"{PDF_CONVERT_PREFIX}{stem}.pdf")
        if dirname:
            os.makedirs(dirname, exist_ok=True)
        with open(new_path, "wb") as handle:
            handle.write(data)
        logger.info("Saved converted PDF to disk", path=new_path)
        return new_path
