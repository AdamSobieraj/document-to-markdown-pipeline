"""Plain-text parser (TXT, MD, JSON, XML, …).

Code-like extensions (JSON/XML/XSD/…) are wrapped in Markdown fenced blocks
so they survive rendering downstream.
"""

import structlog
from langchain_core.documents import Document

from docmd.domain.parsers.base import BaseDocumentParser, FileSource

logger = structlog.get_logger(__name__)

#: Extensions that get fenced in a code block when converted.
_CODE_BLOCK_EXTS = frozenset({"json", "xml", "xsd", "yaml", "yml", "js", "py", "java", "html", "csv"})


class TextParser(BaseDocumentParser):
    """Parses text files; adds Markdown code blocks for code-like content."""

    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:
        try:
            content = self._read(file_source)
            if not content.strip():
                return []

            ext_clean = ext.lstrip(".").lower()
            md_content = f"```{ext_clean}\n{content}\n```" if ext_clean in _CODE_BLOCK_EXTS else content

            return [Document(page_content=md_content, metadata={"page_number": 1})]
        except Exception as exc:  # noqa: BLE001 - parser contract: fail soft, report via logs
            logger.error("Text read failed", source=type(file_source).__name__, error=str(exc))
            return []

    @staticmethod
    def _read(file_source: FileSource) -> str:
        if isinstance(file_source, str):
            with open(file_source, encoding="utf-8", errors="replace") as handle:
                return handle.read()
        if isinstance(file_source, bytes):
            return file_source.decode("utf-8", errors="replace")
        return file_source.read().decode("utf-8", errors="replace")
