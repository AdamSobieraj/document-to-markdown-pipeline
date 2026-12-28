"""Local-filesystem source artifact store (implements ``SourceArtifactStore``)."""

import os

import structlog

from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.source_store import SourceArtifactStore

logger = structlog.get_logger(__name__)


class LocalSourceArtifactStore(SourceArtifactStore):
    """Stores converted PDFs back into the source directory, next to the original."""

    def _converted_path(self, source_key: str) -> str:
        dirname = os.path.dirname(source_key)
        stem = os.path.splitext(os.path.basename(source_key))[0]
        return os.path.join(dirname, f"{PDF_CONVERT_PREFIX}{stem}.pdf")

    def converted_key_for(self, source_key: str) -> str:
        return self._converted_path(source_key)

    def save_converted_pdf(self, source_key: str, data: bytes) -> str:
        new_path = self._converted_path(source_key)
        dirname = os.path.dirname(new_path)
        if dirname:
            os.makedirs(dirname, exist_ok=True)
        with open(new_path, "wb") as handle:
            handle.write(data)
        logger.info("Saved converted PDF to disk", path=new_path)
        return new_path

    def delete_converted_pdf(self, source_key: str) -> None:
        path = self._converted_path(source_key)
        try:
            os.remove(path)
        except FileNotFoundError:
            logger.debug("Converted PDF already absent", path=path)
        else:
            logger.info("Deleted converted PDF from disk", path=path)
