"""In-memory fakes implementing the data loader/saver, vision, and conversion ports."""

import posixpath
from collections.abc import Iterator, Mapping
from typing import Any

from docmd.domain.errors import TransientError
from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.converter import OfficeToPdfConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.ports.errors import FIELD_ERROR, FIELD_ERROR_TYPE, ErrorReporter
from docmd.ports.source_store import SourceArtifactStore
from docmd.ports.tracing import Span, Tracer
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
    """Records saves in memory; URLs are ``memory://``.

    ``fail_on_save_markdown`` / ``fail_on_save_metadata`` raise on the matching
    save so tests can exercise the pipeline's error handling for a failed save.
    """

    def __init__(self, *, fail_on_save_markdown: bool = False, fail_on_save_metadata: bool = False) -> None:
        self.markdown: dict[str, str] = {}
        self.metadata: dict[str, dict[str, Any]] = {}
        self.fail_on_save_markdown = fail_on_save_markdown
        self.fail_on_save_metadata = fail_on_save_metadata

    def save_markdown(self, file_key: str, content: str) -> str:
        key = f"{file_key}.md"
        if self.fail_on_save_markdown:
            raise RuntimeError("save_markdown failure (fake)")
        self.markdown[key] = content
        return key

    def save_metadata(self, file_key: str, metadata: dict[str, Any]) -> str:
        key = f"{file_key}_metadata.json"
        if self.fail_on_save_metadata:
            raise RuntimeError("save_metadata failure (fake)")
        self.metadata[key] = metadata
        return key

    def get_markdown_url(self, markdown_key: str) -> str:
        return f"memory://{markdown_key}"

    def output_exists(self, source_key: str) -> bool:
        return f"{source_key}.md" in self.markdown and f"{source_key}_metadata.json" in self.metadata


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

    def converted_key_for(self, source_key: str) -> str:
        return _converted_key(source_key)

    def delete_converted_pdf(self, source_key: str) -> None:
        self.stored.pop(_converted_key(source_key), None)


class FakeErrorReporter(ErrorReporter):
    """Records reported errors in memory; never raises (mirrors the adapter).

    ``fail_delivery=True`` simulates a backend outage so the "never raises"
    contract can be exercised on the fake just like on a real adapter.
    """

    def __init__(self, *, fail_delivery: bool = False) -> None:
        self.reports: list[dict[str, Any]] = []
        self.delivery_failures: int = 0
        self._fail_delivery = fail_delivery

    def report_error(
        self,
        message: str,
        *,
        error: BaseException | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        # Flat, top-level fields — mirrors the structlog adapter's observable output.
        record: dict[str, Any] = {"message": message}
        if context:
            record.update(context)
        if error is not None:
            record.setdefault(FIELD_ERROR, f"{type(error).__name__}: {error}")
            record.setdefault(FIELD_ERROR_TYPE, type(error).__name__)
        try:
            if self._fail_delivery:
                raise RuntimeError("simulated delivery failure (fake)")
            self.reports.append(record)
        except Exception:  # noqa: BLE001 - the port must never raise, so failures are counted
            self.delivery_failures += 1


class FakeSpan(Span):
    """Records every span operation in memory so tests can assert on them.

    Mirrors the :class:`Span` contract: nothing raises; attributes, status,
    exceptions and the ``ended`` flag are all observable after the run.
    """

    def __init__(self, name: str, *, parent: FakeSpan | None = None) -> None:
        self.name = name
        self.parent = parent
        self.attributes: dict[str, object] = {}
        self.status_ok: bool | None = None
        self.status_message: str = ""
        self.exceptions: list[BaseException] = []
        self.ended = False

    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        self.attributes[key] = value

    def set_status(self, ok: bool, message: str = "") -> None:
        self.status_ok = ok
        self.status_message = message

    def record_exception(self, exc: Exception) -> None:
        self.exceptions.append(exc)

    def end(self) -> None:
        self.ended = True


class FakeTracer(Tracer):
    """Records every span started (in creation order) and the ``shutdown`` call.

    The contract fake for the :class:`Tracer` port, exercised both standalone
    and through :class:`MarkDownConverter`.
    """

    def __init__(self) -> None:
        self.spans: list[FakeSpan] = []
        self.shutdown_calls = 0

    def start_span(self, name: str, *, parent: Span | None = None) -> Span:
        fake_parent = parent if isinstance(parent, FakeSpan) else None
        span = FakeSpan(name, parent=fake_parent)
        self.spans.append(span)
        return span

    def shutdown(self) -> None:
        self.shutdown_calls += 1
