"""Contract tests for the ``OfficeToPdfConverter`` + ``SourceArtifactStore`` ports.

The same behavioral assertions run against every implementation. An
implementation that passes this suite is interchangeable at the port boundary.

The ``SourceArtifactStore`` suite runs over the in-memory fake and the
local-filesystem adapter. Implementations may derive the stored path with
different path modules, so the contract asserts the *shape* of the key
(``pdfconvert_<stem>.pdf`` next to the source) plus a data round-trip, not an
exact key string.

The live Gotenberg test only runs when ``GOTENBERG_BASE_URL`` is set (it is a
``live``-tier test and is never part of CI).
"""

import os

import pytest

from docmd.domain.errors import PipelineError
from docmd.domain.office_conversion import PDF_CONVERT_PREFIX
from docmd.ports.converter import OfficeToPdfConverter
from docmd.ports.source_store import SourceArtifactStore
from tests.fakes.fakes import FakeOfficeToPdfConverter, FakeSourceArtifactStore

CONVERTED_PDF = b"%PDF-1.4 contract"
OFFICE_BYTES = b"PK\x03\x04 contract docx"
FILENAME = "raport.docx"
SOURCE_KEY = "general/raport.docx"


# ---------------------------------------------------------------------------
# OfficeToPdfConverter contract
# ---------------------------------------------------------------------------


@pytest.fixture
def converter() -> OfficeToPdfConverter:
    return FakeOfficeToPdfConverter(pdf=CONVERTED_PDF)


def test_converter_implements_port(converter: OfficeToPdfConverter) -> None:
    assert isinstance(converter, OfficeToPdfConverter)


def test_converter_returns_pdf_bytes(converter: OfficeToPdfConverter) -> None:
    out = converter.convert_to_pdf(OFFICE_BYTES, filename=FILENAME)
    assert isinstance(out, bytes)
    assert out.startswith(b"%PDF")


def test_converter_failure_raises_pipeline_error() -> None:
    failing = FakeOfficeToPdfConverter(fail=True)
    with pytest.raises(PipelineError):
        failing.convert_to_pdf(OFFICE_BYTES, filename=FILENAME)


@pytest.mark.skipif(
    not os.environ.get("GOTENBERG_BASE_URL"),
    reason="GOTENBERG_BASE_URL not set; skipping live Gotenberg contract test",
)
def test_live_gotenberg_roundtrip() -> None:
    """Real Gotenberg round-trip (``live`` tier; never runs in CI)."""
    import io

    from docx import Document as DocxDocument

    from docmd.adapters.http.gotenberg import GotenbergConverter
    from docmd.config import GotenbergSettings

    doc = DocxDocument()
    doc.add_paragraph("live conversion body")
    buffer = io.BytesIO()
    doc.save(buffer)

    settings = GotenbergSettings(
        base_url=os.environ["GOTENBERG_BASE_URL"],
        api_key=os.environ.get("GOTENBERG_API_KEY") or None,
        timeout_seconds=float(os.environ.get("GOTENBERG_TIMEOUT") or 120),
    )
    converter = GotenbergConverter(settings)
    out = converter.convert_to_pdf(buffer.getvalue(), filename=FILENAME)
    assert out.startswith(b"%PDF")


# ---------------------------------------------------------------------------
# SourceArtifactStore contract (fake + local)
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_store() -> SourceArtifactStore:
    return FakeSourceArtifactStore()


@pytest.fixture
def local_store(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> SourceArtifactStore:
    from pathlib import Path

    from docmd.adapters.local.source_store import LocalSourceArtifactStore

    base = Path(str(tmp_path))
    (base / "general").mkdir(parents=True, exist_ok=True)
    (base / "general" / "raport.docx").write_bytes(OFFICE_BYTES)
    # The local store writes next to the source; resolve the relative source key
    # under tmp_path so the suite never writes outside the test sandbox.
    monkeypatch.chdir(base)
    return LocalSourceArtifactStore()


@pytest.fixture(params=["fake_store", "local_store"])
def store(request: pytest.FixtureRequest) -> SourceArtifactStore:
    return request.getfixturevalue(request.param)


def test_store_implements_port(store: SourceArtifactStore) -> None:
    assert isinstance(store, SourceArtifactStore)


def test_store_returns_pdfconvert_key(store: SourceArtifactStore) -> None:
    key = store.save_converted_pdf(SOURCE_KEY, CONVERTED_PDF)
    basename = os.path.basename(key)
    assert basename.startswith(PDF_CONVERT_PREFIX)
    assert basename.endswith(".pdf")
    stem = basename[len(PDF_CONVERT_PREFIX) : -len(".pdf")]
    assert stem == os.path.splitext(os.path.basename(SOURCE_KEY))[0]


def test_store_keeps_source_directory(store: SourceArtifactStore) -> None:
    key = store.save_converted_pdf(SOURCE_KEY, CONVERTED_PDF)
    assert os.path.dirname(key).replace("\\", "/") == os.path.dirname(SOURCE_KEY).replace("\\", "/")


def test_store_data_roundtrip(store: SourceArtifactStore) -> None:
    key = store.save_converted_pdf(SOURCE_KEY, CONVERTED_PDF)
    if isinstance(store, FakeSourceArtifactStore):
        assert store.stored[key] == CONVERTED_PDF
    else:
        from pathlib import Path

        assert Path(key).read_bytes() == CONVERTED_PDF


def test_store_converted_key_for_matches_save(store: SourceArtifactStore) -> None:
    """``converted_key_for`` predicts the exact key ``save_converted_pdf`` writes."""
    predicted = store.converted_key_for(SOURCE_KEY)
    saved = store.save_converted_pdf(SOURCE_KEY, CONVERTED_PDF)
    assert os.path.normpath(predicted) == os.path.normpath(saved)
    basename = os.path.basename(predicted)
    assert basename.startswith(PDF_CONVERT_PREFIX)
    assert basename.endswith(".pdf")


def test_store_delete_converted_pdf_is_idempotent(store: SourceArtifactStore) -> None:
    """Deleting a converted PDF twice is a no-op, not an error."""
    store.save_converted_pdf(SOURCE_KEY, CONVERTED_PDF)
    store.delete_converted_pdf(SOURCE_KEY)
    store.delete_converted_pdf(SOURCE_KEY)  # must not raise
