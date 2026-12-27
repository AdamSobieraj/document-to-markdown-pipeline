"""PowerPoint (.pptx) parser — each slide becomes one Markdown document."""

import io
import os

import structlog
from langchain_core.documents import Document
from pptx import Presentation

from docmd.domain.parsers.base import BaseDocumentParser, FileSource

logger = structlog.get_logger(__name__)


class PptxParser(BaseDocumentParser):
    """Parses PowerPoint slides (text + tables) into Markdown documents."""

    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:
        documents: list[Document] = []
        source_name = os.path.basename(file_source) if isinstance(file_source, str) else "memory_stream"

        try:
            if isinstance(file_source, bytes):
                file_source = io.BytesIO(file_source)

            prs = Presentation(file_source)

            for slide_index, slide in enumerate(prs.slides):
                md_lines: list[str] = []
                md_lines.append(f"## Slide {slide_index + 1}")

                for shape in slide.shapes:
                    if shape.has_text_frame:
                        for paragraph in shape.text_frame.paragraphs:
                            text = paragraph.text.strip()
                            if text:
                                if paragraph.level > 0:
                                    md_lines.append(f"- {text}")
                                else:
                                    md_lines.append(text)
                    elif shape.has_table:
                        table = shape.table
                        for row_idx, row in enumerate(table.rows):
                            row_data = [cell.text_frame.text.replace("\n", " ").strip() for cell in row.cells]
                            md_lines.append("| " + " | ".join(row_data) + " |")

                            if row_idx == 0:
                                separator = (
                                    "|-" + "-|-".join(["-" * len(c) if len(c) > 0 else "-" for c in row_data]) + "-|"
                                )
                                md_lines.append(separator)

                if len(md_lines) > 1:  # skip empty slides (heading only)
                    documents.append(
                        Document(
                            page_content="\n\n".join(md_lines).strip(),
                            metadata={"page_number": slide_index + 1},
                        )
                    )

            return documents
        except Exception as exc:  # noqa: BLE001 - parser contract: fail soft, report via logs
            logger.error("PPTX parse failed", source=source_name, error=str(exc))
            return []
