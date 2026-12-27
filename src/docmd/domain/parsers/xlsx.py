"""Excel (.xlsx) parser — each worksheet becomes one Markdown table document."""

import io
import os

import openpyxl
import structlog
from langchain_core.documents import Document

from docmd.domain.parsers.base import BaseDocumentParser, FileSource

logger = structlog.get_logger(__name__)


class XlsxParser(BaseDocumentParser):
    """Parses Excel workbooks into Markdown tables (one document per sheet)."""

    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:
        documents: list[Document] = []
        source_name = os.path.basename(file_source) if isinstance(file_source, str) else "memory_stream"

        try:
            if isinstance(file_source, bytes):
                file_source = io.BytesIO(file_source)

            wb = openpyxl.load_workbook(file_source, data_only=True)

            for sheet_index, sheet in enumerate(wb.worksheets):
                md_lines = [f"## Sheet: {sheet.title}\n"]

                rows = list(sheet.iter_rows(values_only=True))
                if not rows:
                    continue

                for row_idx, row in enumerate(rows):
                    if any(cell is not None for cell in row):
                        clean_row = [str(cell).strip().replace("\n", " ") if cell is not None else "" for cell in row]
                        md_lines.append("| " + " | ".join(clean_row) + " |")

                        if row_idx == 0:
                            separator = (
                                "|-" + "-|-".join(["-" * len(c) if len(c) > 0 else "-" for c in clean_row]) + "-|"
                            )
                            md_lines.append(separator)

                if len(md_lines) > 1:
                    documents.append(
                        Document(
                            page_content="\n".join(md_lines),
                            metadata={"page_number": sheet_index + 1, "sheet_name": sheet.title},
                        )
                    )

            return documents
        except Exception as exc:  # noqa: BLE001 - parser contract: fail soft, report via logs
            logger.error("XLSX parse failed", source=source_name, error=str(exc))
            return []
