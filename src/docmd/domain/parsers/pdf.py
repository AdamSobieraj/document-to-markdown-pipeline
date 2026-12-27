"""PDF parser — renders pages and asks a :class:`VisionClient` for Markdown.

PyMuPDF (``fitz``) is imported lazily so non-PDF workloads never pay for
it. All LLM access goes through the injected ``VisionClient`` port — this
module never touches the ``openai`` SDK or ``os.environ``.
"""

import base64
import os
import time
from collections.abc import Mapping
from typing import Any

import structlog
from langchain_core.documents import Document

from docmd.domain.parsers.base import BaseDocumentParser, FileSource
from docmd.ports.vision import VisionClient

logger = structlog.get_logger(__name__)

_SYSTEM_PROMPT = (
    "You are an expert document OCR and layout parsing assistant. "
    "Extract the text, tables, and formatting from the provided document image "
    "and output it EXACTLY as clean Markdown. "
    "Rules:\n"
    "- Preserve heading levels (#, ##, etc.)\n"
    "- Convert tables to Markdown tables.\n"
    "- Do not add ANY conversational filler (e.g., 'Here is the markdown:').\n"
    "- Stop generating immediately when you reach the end of the page content."
)

_USER_PROMPT = "Extract all text and layout from this document page into Markdown."


class PdfParser(BaseDocumentParser):
    """PDF → Markdown via a vision model (one document per page)."""

    def __init__(
        self,
        vision_client: VisionClient,
        *,
        dpi_scale: float = 1.2,
        top_margin_crop: float = 50.0,
        bottom_margin_crop: float = 60.0,
        left_margin_crop: float = 0.0,
        right_margin_crop: float = 0.0,
        max_tokens_per_page: int = 4000,
    ) -> None:
        self._vision = vision_client
        self.dpi_scale = dpi_scale
        self.max_tokens_per_page = max_tokens_per_page
        self._top_margin = top_margin_crop
        self._bottom_margin = bottom_margin_crop
        self._left_margin = left_margin_crop
        self._right_margin = right_margin_crop
        self._margins_enabled = any((top_margin_crop, bottom_margin_crop, left_margin_crop, right_margin_crop))

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:

        source_name = self._get_source_name(file_source)
        documents: list[Document] = []

        try:
            pdf_doc, original_page_dims = self._load_and_precrop_pdf(file_source)
            total_pages = len(pdf_doc)
            logger.info("PDF processing started", source=source_name, pages=total_pages)

            for page_idx in range(total_pages):
                page_no = page_idx + 1
                page = pdf_doc[page_idx]

                logger.info("Preparing page image", page=page_no, total=total_pages)
                start_time = time.time()
                image_b64 = self._pdf_page_to_base64(page)
                payload_mb = len(image_b64) / (1024 * 1024)
                logger.info(
                    "Sending page to vision endpoint", page=page_no, total=total_pages, payload_mb=round(payload_mb, 2)
                )

                md_text = self._vision.extract_markdown(
                    system_prompt=_SYSTEM_PROMPT,
                    user_prompt=_USER_PROMPT,
                    image_b64=image_b64,
                    max_tokens=self.max_tokens_per_page,
                )
                elapsed = time.time() - start_time

                if md_text:
                    logger.info("Page converted", page=page_no, total=total_pages, seconds=round(elapsed, 1))
                    metadata: dict[str, Any] = {
                        "page_number": page_no,
                        "total_pages": total_pages,
                        "source": source_name,
                        "parser": "openai_compatible_vision",
                        "margin_top_pt": self._top_margin,
                        "margin_bottom_pt": self._bottom_margin,
                    }
                    if page_no in original_page_dims:
                        width, height = original_page_dims[page_no]
                        metadata["original_page_width_pt"] = width
                        metadata["original_page_height_pt"] = height

                    documents.append(Document(page_content=md_text.strip(), metadata=metadata))
                else:
                    logger.error(
                        "Page conversion failed (empty result)",
                        page=page_no,
                        total=total_pages,
                        seconds=round(elapsed, 1),
                    )

            pdf_doc.close()
            logger.info(
                "PDF processing finished",
                source=source_name,
                pages_ok=len(documents),
                pages_total=total_pages,
            )
            return documents
        except Exception as exc:  # noqa: BLE001 - keep partial results, report via logs
            logger.error("PDF parse failed", source=source_name, error=str(exc))
            return documents

    def diagnostics(self) -> dict[str, str]:
        """Static description of the parser engine (for ``--info`` style tooling)."""
        return {
            "engine": "VisionClient (OpenAI-compatible)",
            "dpi_scale": str(self.dpi_scale),
            "margins_enabled": str(self._margins_enabled),
            "max_tokens_per_page": str(self.max_tokens_per_page),
        }

    # ------------------------------------------------------------------
    # PyMuPDF layer
    # ------------------------------------------------------------------

    def _load_and_precrop_pdf(self, file_source: FileSource) -> tuple[Any, Mapping[int, tuple[float, float]]]:
        import fitz

        if isinstance(file_source, str):
            pdf_doc = fitz.Document(file_source)
        elif isinstance(file_source, bytes):
            pdf_doc = fitz.Document(stream=file_source, filetype="pdf")
        else:
            file_source.seek(0)
            pdf_doc = fitz.Document(stream=file_source.read(), filetype="pdf")

        original_dims: dict[int, tuple[float, float]] = {}
        for page_idx, page in enumerate(pdf_doc):
            rect = page.rect
            original_dims[page_idx + 1] = (rect.width, rect.height)

            if self._margins_enabled:
                new_x0 = rect.x0 + self._left_margin
                new_y0 = rect.y0 + self._top_margin
                new_x1 = rect.x1 - self._right_margin
                new_y1 = rect.y1 - self._bottom_margin

                if (new_x1 - new_x0) > 100 and (new_y1 - new_y0) > 100:
                    page.set_cropbox(fitz.Rect(new_x0, new_y0, new_x1, new_y1))

        return pdf_doc, original_dims

    def _pdf_page_to_base64(self, page: Any) -> str:
        import fitz

        matrix = fitz.Matrix(self.dpi_scale, self.dpi_scale)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        return base64.b64encode(pixmap.tobytes("jpeg")).decode("utf-8")

    @staticmethod
    def _get_source_name(file_source: FileSource) -> str:
        if isinstance(file_source, str):
            return os.path.basename(file_source)
        return "memory_stream"
