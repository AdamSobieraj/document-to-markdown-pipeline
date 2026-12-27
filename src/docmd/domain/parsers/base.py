"""Parser base class (port-like contract for document parsers)."""

from abc import ABC, abstractmethod
from io import BytesIO

from langchain_core.documents import Document

#: Accepted parser inputs: a file path, raw bytes, or an in-memory stream.
FileSource = str | bytes | BytesIO


class BaseDocumentParser(ABC):
    """Abstract base for all document parsers.

    A parser converts one document into a list of :class:`Document` objects
    whose ``page_content`` is Markdown. Parsers are pure conversion logic —
    no storage, no network (the PDF parser delegates to the ``VisionClient``
    port, injected at construction).
    """

    @abstractmethod
    def parse(self, file_source: FileSource, *, ext: str = "") -> list[Document]:
        """Parse a file (path, bytes or stream) into Markdown documents.

        Args:
            file_source: Local path, raw bytes, or in-memory stream.
            ext: Lower-cased file extension (e.g. ``".txt"``); parsers may
                use it for format-specific decisions.
        """
