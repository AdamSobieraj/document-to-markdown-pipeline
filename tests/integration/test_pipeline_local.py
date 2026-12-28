"""End-to-end pipeline tests with the real local adapters.

No network: PDFs are rendered with fitz and the vision call is faked.
"""

import io
import json
from pathlib import Path

import fitz
import pytest
from langchain_core.documents import Document

from docmd.adapters.local.loader import LocalDataLoader
from docmd.adapters.local.saver import LocalDataSaver
from docmd.adapters.local.source_store import LocalSourceArtifactStore
from docmd.domain.errors import PreFlightValidationError
from docmd.domain.parsers.pdf import PdfParser
from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.pipeline import MarkDownConverter
from tests.fakes.fakes import FakeOfficeToPdfConverter, FakeVisionClient


def _write(base: Path, rel: str, payload: bytes) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _make_pdf(text: str = "Hello PDF") -> bytes:
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text)
    buf = doc.tobytes()
    doc.close()
    return buf


def _make_docx() -> bytes:
    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.add_paragraph("integration docx body")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _make_xlsx() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["h1", "h2"])
    ws.append(["v1", "v2"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _make_pptx() -> bytes:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "integration pptx"
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _converter(tmp_path: Path) -> MarkDownConverter:
    selector = ParserSelector(
        pdf_parser_factory=lambda: PdfParser(FakeVisionClient(markdown="# Fake PDF page\n\nextracted body"))
    )
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=LocalDataLoader(str(tmp_path)),
        saver=LocalDataSaver(str(tmp_path), source_directory=str(tmp_path)),
        parser_selector=selector,
        max_file_size_mb=100,
    )


def test_text_files_end_to_end(tmp_path: Path) -> None:
    _write(tmp_path, "general/note.txt", b"plain note body")
    _write(tmp_path, "standards/iso.md", b"# standard\n\nbody text")
    _write(tmp_path, "data/config.json", b'{"k": 1}')

    converter = _converter(tmp_path)
    results = converter.process_all_files()

    assert len(results) == 3
    assert all(r["status"] == "success" for r in results)

    # markdown output lands under <out-dir>/<domain>/ (source structure mirrored)
    notes_md = tmp_path / "general" / "note.md"
    assert notes_md.is_file()
    assert "plain note body" in notes_md.read_text(encoding="utf-8")

    # metadata json alongside, with the documented shape
    meta_path = tmp_path / "general" / "note_metadata.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["domain"] == "general"
    assert meta["source"].startswith("file://")
    assert "local" in meta["tags"]


def test_office_files_end_to_end(tmp_path: Path) -> None:
    _write(tmp_path, "general/d.docx", _make_docx())
    _write(tmp_path, "general/s.xlsx", _make_xlsx())
    _write(tmp_path, "general/p.pptx", _make_pptx())

    results = _converter(tmp_path).process_all_files()
    assert len(results) == 3
    assert all(r["status"] == "success" for r in results)


def test_pdf_end_to_end_with_fake_vision(tmp_path: Path) -> None:
    _write(tmp_path, "general/doc.pdf", _make_pdf())

    results = _converter(tmp_path).process_all_files()
    assert len(results) == 1
    assert results[0]["status"] == "success"
    doc = results[0]["documents"][0]
    assert "Fake PDF page" in doc.page_content
    assert doc.metadata["parser"] == "openai_compatible_vision"
    assert results[0]["metadata"]["title"] == "doc.pdf"


def test_docx_converted_to_pdf_end_to_end(tmp_path: Path) -> None:
    """docx → Gotenberg (faked) → PDF stored in-source → PDF/vision path.

    Uses the REAL local source store (disk write) and the real local saver, so
    the derived naming (``pdfconvert_raport.pdf/.md/_metadata.json``) is
    exercised end to end; only the converter and the vision call are faked.
    """
    _write(tmp_path, "general/raport.docx", _make_docx())

    vision = FakeVisionClient(markdown="# Converted PDF\n\nbody text")
    office = FakeOfficeToPdfConverter(pdf=_make_pdf())
    selector = ParserSelector(pdf_parser_factory=lambda: PdfParser(vision))
    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=LocalDataLoader(str(tmp_path)),
        saver=LocalDataSaver(str(tmp_path), source_directory=str(tmp_path)),
        parser_selector=selector,
        max_file_size_mb=100,
        office_converter=office,
        source_store=LocalSourceArtifactStore(),
    )

    results = conv.process_all_files()

    assert len(results) == 1
    assert results[0]["status"] == "success"
    # The converter was called with the raw docx bytes + the original filename.
    assert office.calls and office.calls[0]["filename"] == "raport.docx"
    # The converted PDF is written back into the source location.
    converted_pdf = tmp_path / "general" / "pdfconvert_raport.pdf"
    assert converted_pdf.is_file()
    assert converted_pdf.read_bytes().startswith(b"%PDF")
    # The PDF (vision) path ran on the converted bytes.
    assert vision.calls
    # The effective file key is the converted artifact.
    assert results[0]["file_key"].endswith("pdfconvert_raport.pdf")
    # Markdown + metadata are named after the converted PDF.
    md = tmp_path / "general" / "pdfconvert_raport.md"
    assert md.is_file()
    assert "Converted PDF" in md.read_text(encoding="utf-8")
    meta = json.loads((tmp_path / "general" / "pdfconvert_raport_metadata.json").read_text(encoding="utf-8"))
    assert meta["title"] == "pdfconvert_raport.pdf"
    assert meta["source"].endswith("pdfconvert_raport.pdf")


def test_pdf_without_vision_factory_is_a_per_file_error(tmp_path: Path) -> None:
    _write(tmp_path, "general/doc.pdf", _make_pdf())

    converter = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=LocalDataLoader(str(tmp_path)),
        saver=LocalDataSaver(str(tmp_path)),
        parser_selector=ParserSelector(),  # no pdf factory
        max_file_size_mb=100,
    )
    results = converter.process_all_files()
    assert len(results) == 1
    assert results[0]["status"] == "error"
    assert "factory" in results[0]["error"].lower()


def test_empty_file_aborts_pipeline(tmp_path: Path) -> None:
    _write(tmp_path, "general/empty.txt", b"")
    converter = _converter(tmp_path)
    with pytest.raises(PreFlightValidationError) as exc:
        converter.process_all_files()
    assert exc.value.issues[0][1] == "empty_file"


def test_result_document_contract(tmp_path: Path) -> None:
    _write(tmp_path, "general/note.txt", b"contract body")
    results = _converter(tmp_path).process_all_files()
    docs = results[0]["documents"]
    assert docs and all(isinstance(d, Document) for d in docs)
    assert results[0]["document_count"] == len(docs)
    assert results[0]["metadata"]["title"] == "note.txt"
