"""Pipeline hardening: idempotent skip, false-success fix, converted-PDF cleanup.

The fake-only cases exercise the pipeline feature logic directly; the skip test
uses the real local adapters (with separate in/out directories so the output
never contaminates the input listing).
"""

from pathlib import Path

import fitz

from docmd.adapters.local.loader import LocalDataLoader
from docmd.adapters.local.saver import LocalDataSaver
from docmd.domain.parsers.pdf import PdfParser
from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.pipeline import MarkDownConverter
from tests.fakes.fakes import (
    FakeDataLoader,
    FakeDataSaver,
    FakeOfficeToPdfConverter,
    FakeSourceArtifactStore,
    FakeVisionClient,
)


def _make_pdf(text: str = "page") -> bytes:
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    buf = doc.tobytes()
    doc.close()
    return buf


def test_skip_existing_skips_completed_output(tmp_path: Path) -> None:
    src = tmp_path / "in"
    out = tmp_path / "out"
    (src / "general").mkdir(parents=True)
    (src / "general" / "note.txt").write_bytes(b"plain note body")

    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=LocalDataLoader(str(src)),
        saver=LocalDataSaver(str(out), source_directory=str(src)),
        parser_selector=ParserSelector(),
        skip_existing=True,
    )

    first = conv.process_all_files()
    assert len(first) == 1 and first[0]["status"] == "success"

    # A re-run resumes: the completed file is skipped, not reprocessed.
    second = conv.process_all_files()
    assert len(second) == 1
    assert second[0]["status"] == "skipped"


def test_failed_metadata_save_is_reported_as_error() -> None:
    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader({"general/note.txt": b"plain note body"}),
        saver=FakeDataSaver(fail_on_save_metadata=True),
        parser_selector=ParserSelector(),
    )
    result = conv.process_single_file("general/note.txt")
    assert result["status"] == "error"
    assert "save markdown/metadata" in result["error"]
    assert "metadata" not in result  # no hidden failure dict masquerading as success


def test_failed_markdown_save_is_reported_as_error() -> None:
    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader({"general/note.txt": b"plain note body"}),
        saver=FakeDataSaver(fail_on_save_markdown=True),
        parser_selector=ParserSelector(),
    )
    result = conv.process_single_file("general/note.txt")
    assert result["status"] == "error"
    assert "save markdown/metadata" in result["error"]


def test_cleanup_removes_converted_pdf() -> None:
    store = FakeSourceArtifactStore()
    conv = MarkDownConverter(
        source_type="s3",
        destination_type="s3",
        loader=FakeDataLoader({"general/raport.docx": b"PK\x03\x04 docx"}),
        saver=FakeDataSaver(),
        parser_selector=ParserSelector(
            pdf_parser_factory=lambda: PdfParser(FakeVisionClient(markdown="# Converted\n\nbody"))
        ),
        office_converter=FakeOfficeToPdfConverter(pdf=_make_pdf()),
        source_store=store,
        cleanup_converted_pdf=True,
    )
    result = conv.process_single_file("general/raport.docx")
    assert result["status"] == "success"
    # The generated pdfconvert_ artifact is removed after processing.
    assert store.converted_key_for("general/raport.docx") not in store.stored


def test_converted_pdf_kept_when_cleanup_disabled() -> None:
    store = FakeSourceArtifactStore()
    conv = MarkDownConverter(
        source_type="s3",
        destination_type="s3",
        loader=FakeDataLoader({"general/raport.docx": b"PK\x03\x04 docx"}),
        saver=FakeDataSaver(),
        parser_selector=ParserSelector(
            pdf_parser_factory=lambda: PdfParser(FakeVisionClient(markdown="# Converted\n\nbody"))
        ),
        office_converter=FakeOfficeToPdfConverter(pdf=_make_pdf()),
        source_store=store,
        cleanup_converted_pdf=False,
    )
    result = conv.process_single_file("general/raport.docx")
    assert result["status"] == "success"
    # With cleanup off, the artifact is retained (current behavior).
    assert store.converted_key_for("general/raport.docx") in store.stored
