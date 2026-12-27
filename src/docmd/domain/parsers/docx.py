"""Word (.docx) parser — maps Word styles to Markdown formatting.

Splits documents on explicit page breaks (``w:br[@w:type="page"]``),
rendered page-break markers, or a per-page character budget.
"""

import io
import os

import docx
import structlog
from langchain_core.documents import Document

from docmd.domain.parsers.base import BaseDocumentParser, FileSource

logger = structlog.get_logger(__name__)

#: Heuristic page length when the document has no physical page markers.
MAX_CHARS_PER_PAGE = 2500


class DocxParser(BaseDocumentParser):
    """Parses Word documents into per-page Markdown documents."""

    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:
        documents: list[Document] = []
        source_name = os.path.basename(file_source) if isinstance(file_source, str) else "memory_stream"

        try:
            if isinstance(file_source, bytes):
                file_source = io.BytesIO(file_source)

            doc = docx.Document(file_source)

            current_page_text: list[str] = []
            current_char_count = 0
            page_num = 1

            for para in doc.paragraphs:
                # python-docx maps the 'w:' prefix automatically.
                hard_breaks = para._element.xpath('.//w:br[@w:type="page"]')
                rendered_breaks = para._element.xpath(".//w:lastRenderedPageBreak")

                if hard_breaks or rendered_breaks or current_char_count >= MAX_CHARS_PER_PAGE:
                    joined_text = "\n\n".join(current_page_text).strip()
                    if joined_text:
                        documents.append(Document(page_content=joined_text, metadata={"page_number": page_num}))
                    current_page_text = []
                    current_char_count = 0
                    page_num += 1

                text = para.text.strip()
                if not text:
                    continue

                style = para.style
                style_name = style.name.lower() if style is not None else ""
                md_text = text

                if style_name.startswith("heading"):
                    level = style_name.replace("heading", "").strip()
                    if level.isdigit():
                        md_text = f"{'#' * int(level)} {text}"
                elif "list paragraph" in style_name or "bullet" in style_name:
                    md_text = f"- {text}"
                elif "num" in style_name:
                    md_text = f"1. {text}"

                current_page_text.append(md_text)
                current_char_count += len(md_text)

            if current_page_text:
                joined_text = "\n\n".join(current_page_text).strip()
                if joined_text:
                    documents.append(Document(page_content=joined_text, metadata={"page_number": page_num}))

            return documents
        except Exception as exc:  # noqa: BLE001 - parser contract: fail soft, report via logs
            logger.error("DOCX parse failed", source=source_name, error=str(exc))
            return []
