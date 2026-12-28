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

    @abstractmethod
    def converted_key_for(self, source_key: str) -> str:
        """The key/path where the converted PDF for ``source_key`` is stored
        (``raport.docx`` → ``pdfconvert_raport.pdf``), without writing anything.

        Lets callers (e.g. skip-if-exists) predict the effective output key
        before running the conversion, so they key on the same target as the
        real write.
        """

    @abstractmethod
    def delete_converted_pdf(self, source_key: str) -> None:
        """Best-effort removal of the converted PDF for ``source_key``.

        A no-op when nothing was stored (e.g. already deleted); the "already
        gone" case must not raise. Callers treat this as cleanup, not a
        load-bearing step, so implementations log but do not propagate failures.
        """
