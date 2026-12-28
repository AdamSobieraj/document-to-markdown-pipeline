"""Tests for the office (docx/odt) → PDF → vision routing path.

Covers the pure routing rules in ``docmd.domain.office_conversion`` and the
pipeline's STEP 1.5 behavior (convert → store → follow the PDF path), using the
in-memory fakes. No network, no disk (PDFs are generated in-memory with fitz,
matching ``test_parsers.py``).
"""

import fitz
import pytest

from docmd.domain import office_conversion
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


def _one_page_pdf() -> bytes:
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "converted body")
    buf = doc.tobytes()
    doc.close()
    return buf


# ---------------------------------------------------------------------------
# Pure logic: docmd.domain.office_conversion
# ---------------------------------------------------------------------------


def test_extension_of() -> None:
    assert office_conversion.extension_of("dir/Raport.DOCX") == ".docx"
    assert office_conversion.extension_of("note.txt") == ".txt"
    assert office_conversion.extension_of("noext") == ""


@pytest.mark.parametrize("key", ["raport.docx", "dir/raport.ODT", "a.odt"])
def test_is_office_to_pdf_positive(key: str) -> None:
    assert office_conversion.is_office_to_pdf(key) is True


@pytest.mark.parametrize("key", ["raport.pdf", "sheet.xlsx", "deck.pptx", "note.txt"])
def test_is_office_to_pdf_negative(key: str) -> None:
    assert office_conversion.is_office_to_pdf(key) is False


def test_is_office_to_pdf_custom_extensions() -> None:
    assert office_conversion.is_office_to_pdf("a.pptx", frozenset({".pptx"})) is True
    assert office_conversion.is_office_to_pdf("a.docx", frozenset({".pptx"})) is False


def test_is_converted_artifact() -> None:
    assert office_conversion.is_converted_artifact("pdfconvert_raport.pdf") is True
    assert office_conversion.is_converted_artifact("dir/pdfconvert_a.odt.pdf") is True
    assert office_conversion.is_converted_artifact("raport.pdf") is False
    assert office_conversion.is_converted_artifact("pdfconvertor.txt") is False


# ---------------------------------------------------------------------------
# Pipeline routing (STEP 1.5)
# ---------------------------------------------------------------------------


def _converter(
    files: dict[str, bytes],
    *,
    office_converter: FakeOfficeToPdfConverter | None = None,
    source_store: FakeSourceArtifactStore | None = None,
    extensions: frozenset[str] | None = None,
    vision: FakeVisionClient | None = None,
) -> MarkDownConverter:
    selector = ParserSelector(
        pdf_parser_factory=lambda: PdfParser(vision or FakeVisionClient(markdown="# Converted\n\nbody")),
    )
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader(files),
        saver=FakeDataSaver(),
        parser_selector=selector,
        max_file_size_mb=100,
        office_converter=office_converter,
        source_store=source_store,
        office_extensions=extensions,
    )


def test_docx_routed_through_converter_to_pdf_path() -> None:
    converted_pdf = _one_page_pdf()
    office = FakeOfficeToPdfConverter(pdf=converted_pdf)
    store = FakeSourceArtifactStore()
    vision = FakeVisionClient(markdown="# Converted\n\nbody")
    conv = _converter(
        {"general/raport.docx": b"PK\x03\x04 fake docx"},
        office_converter=office,
        source_store=store,
        vision=vision,
    )

    results = conv.process_all_files()
    assert results[0]["status"] == "success"

    # Converter received the raw docx bytes + the original filename.
    assert office.calls and office.calls[0]["filename"] == "raport.docx"
    assert office.calls[0]["data"] == b"PK\x03\x04 fake docx"
    # The converted PDF is stored back into the source under the pdfconvert_ key.
    assert store.stored == {"general/pdfconvert_raport.pdf": converted_pdf}
    # The converted artifact becomes the effective file key downstream.
    assert results[0]["file_key"] == "general/pdfconvert_raport.pdf"
    # The vision (PDF) path ran.
    assert vision.calls, "the PDF (vision) path must be used after conversion"
    # Metadata reflects the converted PDF as the effective source.
    assert results[0]["metadata"]["title"] == "pdfconvert_raport.pdf"
    assert results[0]["metadata"]["source"].endswith("pdfconvert_raport.pdf")
    # Markdown output is keyed on the converted artifact.
    assert any("pdfconvert_raport" in key for key in conv.saver.markdown)


def test_odt_routed_through_converter_to_pdf_path() -> None:
    office = FakeOfficeToPdfConverter(pdf=_one_page_pdf())
    store = FakeSourceArtifactStore()
    conv = _converter({"general/odt.odt": b"fake odt bytes"}, office_converter=office, source_store=store)

    results = conv.process_all_files()
    assert results[0]["status"] == "success"
    assert store.stored and list(store.stored)[0] == "general/pdfconvert_odt.pdf"
    assert results[0]["file_key"] == "general/pdfconvert_odt.pdf"


def test_conversion_failure_isolated_to_that_file() -> None:
    office = FakeOfficeToPdfConverter(fail=True)
    store = FakeSourceArtifactStore()
    conv = _converter(
        {"general/bad.docx": b"PK\x03\x04 x", "general/ok.txt": b"plain text"},
        office_converter=office,
        source_store=store,
    )

    results = {r["file_key"]: r for r in conv.process_all_files()}
    assert results["general/bad.docx"]["status"] == "error"
    assert "conversion" in results["general/bad.docx"]["error"].lower()
    assert store.stored == {}  # nothing is stored when conversion fails
    assert results["general/ok.txt"]["status"] == "success"  # the rest continues


def test_converter_without_source_store_is_an_error() -> None:
    office = FakeOfficeToPdfConverter(pdf=_one_page_pdf())
    conv = _converter({"general/x.docx": b"PK\x03\x04 x"}, office_converter=office, source_store=None)

    results = conv.process_all_files()
    assert results[0]["status"] == "error"
    assert "store" in results[0]["error"].lower()


def test_legacy_path_when_converter_not_wired() -> None:
    """Without a converter wired, docx goes through the built-in DocxParser."""
    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.add_paragraph("legacy docx body")
    import io

    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()

    office = FakeOfficeToPdfConverter()  # must never be called
    vision = FakeVisionClient()  # must never be called (docx path, not pdf path)
    conv = _converter({"general/legacy.docx": docx_bytes}, vision=vision)  # office_converter=None

    results = conv.process_all_files()
    assert results[0]["status"] == "success"
    assert office.calls == []  # converter never invoked
    assert vision.calls == []  # vision (pdf) path not used
    assert results[0]["file_key"] == "general/legacy.docx"  # key unchanged (not converted)


def test_get_file_list_filters_converted_artifacts_when_converter_wired() -> None:
    office = FakeOfficeToPdfConverter(pdf=_one_page_pdf())
    store = FakeSourceArtifactStore()
    files = {"general/a.docx": b"PK\x03\x04 x", "general/pdfconvert_a.pdf": b"%PDF-1.7"}

    conv = _converter(files, office_converter=office, source_store=store)
    assert conv.get_file_list() == ["general/a.docx"]  # own output is excluded

    # Without a converter wired, artifacts are listed (legacy parity).
    assert _converter(files).get_file_list() == ["general/a.docx", "general/pdfconvert_a.pdf"]


def test_custom_office_extensions_scope() -> None:
    """Only the configured extensions are routed to the converter."""
    office = FakeOfficeToPdfConverter(pdf=_one_page_pdf())
    store = FakeSourceArtifactStore()
    conv = _converter(
        {"general/a.docx": b"PK\x03\x04 x", "general/b.xlsx": b"PK\x03\x04 y"},
        office_converter=office,
        source_store=store,
        extensions=frozenset({".docx"}),
    )

    results = {r["file_key"]: r for r in conv.process_all_files()}
    # .docx is in the configured set → converted to a pdfconvert_ artifact.
    assert results["general/pdfconvert_a.pdf"]["status"] == "success"
    # .xlsx is not in the configured set → not routed to the converter (key unchanged).
    assert "general/b.xlsx" in results
    # The converter was only ever called for .docx.
    assert office.calls and all(call["filename"].endswith(".docx") for call in office.calls)
