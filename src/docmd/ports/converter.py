"""Office→PDF conversion port (Gotenberg / LibreOffice under the hood).

Domain logic never talks to the converter directly — it hands the raw office
bytes and asks for PDF bytes. Swapping the converter (Gotenberg, a local
LibreOffice CLI, …) is an adapter change plus config, nothing else.
"""

from abc import ABC, abstractmethod


class OfficeToPdfConverter(ABC):
    """Port for converting an office document (docx/odt) to PDF bytes."""

    @abstractmethod
    def convert_to_pdf(self, data: bytes, *, filename: str) -> bytes:
        """Convert ``data`` (an office document) to PDF.

        Args:
            data: Raw bytes of the office document.
            filename: Original file name, used to preserve the extension for
                the converter (e.g. ``raport.docx``).

        Returns:
            PDF bytes.

        Raises:
            docmd.domain.errors.PipelineError: if the conversion fails
                (transport error, HTTP error, or a non-PDF response).
        """
