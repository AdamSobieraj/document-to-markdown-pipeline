"""Source artifact store port.

Writes a *derived* artifact (e.g. a converted PDF) back into the source
location, next to the original file. This is distinct from:

  - ``BaseDataLoader`` (read-only), and
  - ``BaseDataSaver`` (writes conversion output to the destination).
"""

from abc import ABC, abstractmethod


class SourceArtifactStore(ABC):
    """Stores generated artifacts back into the source location."""

    @abstractmethod
    def save_converted_pdf(self, source_key: str, data: bytes) -> str:
        """Save ``data`` (PDF bytes) next to the source file.

        The stored name is derived from the source name with the
        ``pdfconvert_`` prefix and a ``.pdf`` extension
        (``raport.docx`` → ``pdfconvert_raport.pdf``).

        Args:
            source_key: Key/path of the original office file.
            data: PDF bytes to store.

        Returns:
            The new key/path of the stored PDF.
        """
