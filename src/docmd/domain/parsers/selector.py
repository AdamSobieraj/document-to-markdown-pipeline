"""Parser selection by file extension, with lazy instantiation.

The PDF parser requires the ``VisionClient`` port, so its *factory* is
injected from the composition root; the selector only instantiates it when
the first PDF is encountered.
"""

import os
import threading
from collections.abc import Callable

import structlog

from docmd.domain.parsers.base import BaseDocumentParser
from docmd.domain.parsers.docx import DocxParser
from docmd.domain.parsers.pptx import PptxParser
from docmd.domain.parsers.text import TextParser
from docmd.domain.parsers.xlsx import XlsxParser

logger = structlog.get_logger(__name__)


class ParserSelector:
    """Maps file extensions to parser instances (cached per extension)."""

    def __init__(
        self,
        pdf_parser_factory: Callable[[], BaseDocumentParser] | None = None,
    ) -> None:
        self._pdf_parser_factory = pdf_parser_factory
        self._parsers: dict[str, BaseDocumentParser] = {}
        self._default_parser = TextParser()
        # Guards the lazy check-and-set below so a factory runs exactly once
        # even when several workers resolve the same extension at the same time.
        self._lock = threading.Lock()

    @property
    def default_parser(self) -> TextParser:
        """Fallback parser for text-like and unknown extensions."""
        return self._default_parser

    def get_parser(self, file_key: str) -> BaseDocumentParser:
        """Returns the parser for a file key (cached after first use).

        Thread-safe: the lazy check-and-set is guarded by a lock, so a factory
        (e.g. the PDF/vision parser) is instantiated exactly once even if several
        workers request the same extension concurrently.
        """
        ext = os.path.splitext(file_key)[1].lower()

        with self._lock:
            if ext == ".pdf":
                if ext not in self._parsers:
                    if self._pdf_parser_factory is None:
                        raise RuntimeError("No PDF parser factory configured (vision endpoint not available)")
                    logger.info("Initializing PDF parser")
                    self._parsers[ext] = self._pdf_parser_factory()
                return self._parsers[ext]

            if ext in {".docx", ".xlsx", ".pptx"}:
                if ext not in self._parsers:
                    if ext == ".docx":
                        new_parser: BaseDocumentParser = DocxParser()
                    elif ext == ".xlsx":
                        new_parser = XlsxParser()
                    else:
                        new_parser = PptxParser()
                    logger.info("Initializing parser", extension=ext)
                    self._parsers[ext] = new_parser
                return self._parsers[ext]

        logger.debug("Using default TextParser", extension=ext)
        return self._default_parser
