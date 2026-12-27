"""Metadata models (pure dataclasses, no I/O).

``FileMetadata`` is the spine of file-level metadata produced by the
conversion pipeline; ``ChunkMetadata`` is the chunk/vector level model used
by downstream RAG tooling (Qdrant payloads).
"""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BaseMetadata:
    """Common fields shared by files and chunks."""

    #: Mandatory URI (``file://`` or ``s3://``).
    source: str
    title: str | None = None
    url: str | None = None
    extension: str | None = None
    domain: str | None = "general"
    tags: list[str] = field(default_factory=list)
    page_number: int | None = None

    # Line numbering in the original file.
    embedding_line_start: int | None = None
    embedding_line_end: int | None = None

    # Line numbering in the original file.
    document_line_start: int | None = None
    document_line_end: int | None = None

    def _clean_dict(self, data: dict[str, Any]) -> dict[str, Any]:
        """Drop ``None`` values; keep every explicitly set value (incl. falsy)."""
        return {key: value for key, value in data.items() if value is not None}


@dataclass
class FileMetadata(BaseMetadata):
    """Whole-file metadata (before any chunking)."""

    def to_dict(self) -> dict[str, Any]:
        return self._clean_dict(asdict(self))


@dataclass
class ChunkMetadata(BaseMetadata):
    """Single chunk / vector payload for the vector store."""

    phrase: str = ""  # chunk content
    phrase_metadata_id: str = ""  # unique id

    #: Container for extra / non-schema data.
    extra_data: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        """Flat dict ready to be stored in the vector store (schema wins over extras)."""
        data = asdict(self)
        extras = data.pop("extra_data", {})
        clean_data = self._clean_dict(data)
        return {**extras, **clean_data}
