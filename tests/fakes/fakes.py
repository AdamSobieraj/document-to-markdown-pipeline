"""In-memory fakes implementing the data loader/saver, vision, and conversion ports."""

import posixpath
from collections.abc import Iterator
from typing import Any

from docmd.domain.errors import TransientError
from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.converter import OfficeToPdfConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.ports.source_store import SourceArtifactStore
from docmd.ports.vision import VisionClient


class FakeDataLoader(BaseDataLoader):
    """In-memory loader over ``{file_key: bytes}``."""

    def __init__(self, files: dict[str, bytes] | None = None, *, default_domain: str = "general") -> None:
        self.files = dict(files or {})
        self._default_domain = default_domain

    def list_files(self) -> Iterator[str]:
        return iter(sorted(self.files))

    def load_raw_data(self, file_key: str) -> bytes:
        return self.files[file_key]

    def extract_domain(self, file_key: str) -> str:
        parts = file_key.strip("/").split("/")
        if len(parts) > 1:
            return parts[0]
        return self._default_domain

    def get_file_size(self, file_key: str) -> int:
        return len(self.files[file_key])

    def load_sample(self, file_key: str, num_bytes: int) -> bytes:
        return self.files[file_key][:num_bytes]

    def build_source_uri(self, file_key: str) -> str:
        return f"memory://{file_key}"


class FakeDataSaver(BaseDataSaver):
    """Records saves in memory; URLs are ``memory://``."""

    def __init__(self) -> None:
        self.markdown: dict[str, str] = {}
        self.metadata: dict[str, dict[str, Any]] = {}

    def save_markdown(self, file_key: str, content: str) -> str:
        key = f"{file_key}.md"
        self.markdown[key] = content
        return key

    def save_metadata(self, file_key: str, metadata: dict[str, Any]) -> str:
        key = f"{file_key}_metadata.json"
        self.metadata[key] = metadata
        return key

    def get_markdown_url(self, markdown_key: str) -> str:
        return f"memory://{markdown_key}"


class FakeVisionClient(VisionClient):
    """Returns fixed markdown per call; ``fail=True`` raises instead."""

    def __init__(self, markdown: str = "fake page", *, fail: bool = False) -> None:
        self.markdown = markdown
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def extract_markdown(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str,
        max_tokens: int,
    ) -> str | None:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "image_b64": image_b64,
                "max_tokens": max_tokens,
            }
        )
        if self.fail:
            raise RuntimeError("vision failure (fake)")
        return self.markdown


class FakeOfficeToPdfConverter(OfficeToPdfConverter):
    """Returns fixed PDF bytes; ``fail=True`` raises a :class:`TransientError`."""

    def __init__(self, pdf: bytes = b"%PDF-1.4 fake", *, fail: bool = False) -> None:
        self.pdf = pdf
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def convert_to_pdf(self, data: bytes, *, filename: str) -> bytes:
        self.calls.append({"data": data, "filename": filename})
        if self.fail:
            raise TransientError("office→PDF conversion failure (fake)")
        return self.pdf


def _converted_key(source_key: str) -> str:
    """``dir/raport.docx`` → ``dir/pdfconvert_raport.pdf`` (POSIX keys)."""
    dirname = posixpath.dirname(source_key)
    basename = posixpath.basename(source_key)
    stem = posixpath.splitext(basename)[0]
    name = f"{PDF_CONVERT_PREFIX}{stem}.pdf"
    return f"{dirname}/{name}" if dirname else name


class FakeSourceArtifactStore(SourceArtifactStore):
    """Records converted PDFs in memory; derives the ``pdfconvert_`` key."""

    def __init__(self) -> None:
        self.stored: dict[str, bytes] = {}

    def save_converted_pdf(self, source_key: str, data: bytes) -> str:
        new_key = _converted_key(source_key)
        self.stored[new_key] = data
        return new_key
