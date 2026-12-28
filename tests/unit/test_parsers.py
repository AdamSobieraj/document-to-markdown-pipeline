"""Tests for the parser selector and the document parsers.

PDF rendering is exercised through :class:`FakeVisionClient` (no network).
The PDF render path is skipped when PyMuPDF (``fitz``) is unavailable.
"""

import io
import threading

import pytest

from docmd.domain.parsers.base import BaseDocumentParser
from docmd.domain.parsers.docx import DocxParser
from docmd.domain.parsers.pdf import PdfParser
from docmd.domain.parsers.pptx import PptxParser
from docmd.domain.parsers.selector import ParserSelector
from docmd.domain.parsers.text import TextParser
from docmd.domain.parsers.xlsx import XlsxParser
from tests.fakes.fakes import FakeVisionClient


@pytest.fixture
def selector() -> ParserSelector:
    return ParserSelector(pdf_parser_factory=lambda: PdfParser(FakeVisionClient()))


def test_selector_routes_binary_extensions_to_dedicated_parsers(selector: ParserSelector) -> None:
    assert isinstance(selector.get_parser("a.docx"), DocxParser)
    assert isinstance(selector.get_parser("a.xlsx"), XlsxParser)
    assert isinstance(selector.get_parser("a.pptx"), PptxParser)


def test_selector_defaults_text_and_unknown_extensions(selector: ParserSelector) -> None:
    for key in ("a.txt", "a.md", "a.json", "a.xml", "a.xsd", "a.unknown"):
        assert selector.get_parser(key) is selector.default_parser
    assert isinstance(selector.default_parser, TextParser)


def test_selector_is_case_insensitive(selector: ParserSelector) -> None:
    assert isinstance(selector.get_parser("a.PDF"), PdfParser)
    assert isinstance(selector.get_parser("a.DOCX"), DocxParser)


def test_pdf_parser_instance_is_cached(selector: ParserSelector) -> None:
    assert selector.get_parser("a.pdf") is selector.get_parser("b.pdf")


def test_selector_without_factory_refuses_pdf() -> None:
    bare = ParserSelector()
    with pytest.raises(RuntimeError, match="factory"):
        bare.get_parser("a.pdf")


def test_selector_is_stable_across_repeated_selection(selector: ParserSelector) -> None:
    assert selector.get_parser("a.docx") is selector.get_parser("a.docx")


def test_selector_pdf_factory_is_called_once_under_concurrency() -> None:
    """The lazy PDF parser must be built exactly once even under a race.

    Without a lock around the check-and-set, concurrent ``get_parser`` calls
    could each observe a missing entry and invoke the factory several times.
    """
    calls: list[int] = []

    def factory() -> BaseDocumentParser:
        calls.append(1)
        return TextParser()

    selector = ParserSelector(pdf_parser_factory=factory)
    threads = [threading.Thread(target=selector.get_parser, args=("report.pdf",)) for _ in range(32)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1, "the PDF parser factory must run exactly once despite concurrent access"


def test_all_routed_parsers_implement_port(selector: ParserSelector) -> None:
    for key in ("a.pdf", "a.docx", "a.xlsx", "a.pptx", "a.txt"):
        assert isinstance(selector.get_parser(key), BaseDocumentParser)


# ---------------------------------------------------------------------------
# TextParser
# ---------------------------------------------------------------------------


def test_text_parser_bytes_source() -> None:
    docs = TextParser().parse(b"line one\nline two", ext=".txt")
    assert len(docs) == 1
    assert "line one" in docs[0].page_content
    assert docs[0].metadata["page_number"] == 1


def test_text_parser_json_gets_fenced_block() -> None:
    docs = TextParser().parse(b'{"a": 1}', ext=".json")
    assert len(docs) == 1
    assert "```json" in docs[0].page_content
    assert docs[0].page_content.endswith("```")


def test_text_parser_file_source(tmp_path) -> None:
    path = tmp_path / "note.txt"
    path.write_bytes(b"file content")
    docs = TextParser().parse(str(path), ext=".txt")
    assert len(docs) == 1
    assert docs[0].page_content.strip() == "file content"


def test_text_parser_empty_content_returns_no_documents() -> None:
    assert TextParser().parse(b"   \n  ", ext=".txt") == []


# ---------------------------------------------------------------------------
# PdfParser (fake vision)
# ---------------------------------------------------------------------------


@pytest.fixture
def one_page_pdf() -> bytes:
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Hello from PDF")
    buf = doc.tobytes()
    doc.close()
    return buf


def test_pdf_parser_uses_vision_client(one_page_pdf: bytes) -> None:
    fake = FakeVisionClient(markdown="# Fake PDF page\n\nextracted text")
    parser = PdfParser(fake)
    docs = parser.parse(one_page_pdf, ext=".pdf")
    assert len(docs) == 1
    assert "Fake PDF page" in docs[0].page_content
    assert fake.calls, "vision client must be called"
    assert docs[0].metadata["parser"] == "openai_compatible_vision"
    assert docs[0].metadata["page_number"] == 1
    assert docs[0].metadata["total_pages"] == 1


def test_pdf_parser_is_fail_soft_when_vision_fails(one_page_pdf: bytes) -> None:
    parser = PdfParser(FakeVisionClient(fail=True))
    # a hard failure must degrade to no pages, not crash the caller
    assert parser.parse(one_page_pdf, ext=".pdf") == []


# ---------------------------------------------------------------------------
# Office parsers
# ---------------------------------------------------------------------------


def _make_docx() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph("office docx body")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _make_xlsx() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["col1", "col2"])
    ws.append(["a", "b"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _make_pptx() -> bytes:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "office pptx title"
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def test_docx_parser_extracts_paragraphs(selector: ParserSelector) -> None:
    docs = selector.get_parser("a.docx").parse(_make_docx(), ext=".docx")
    assert docs, "docx parse produced no documents"
    assert any("office docx body" in d.page_content for d in docs)


def test_xlsx_parser_extracts_rows(selector: ParserSelector) -> None:
    docs = selector.get_parser("a.xlsx").parse(_make_xlsx(), ext=".xlsx")
    assert docs, "xlsx parse produced no documents"
    assert any("col1" in d.page_content for d in docs)


def test_pptx_parser_extracts_slides(selector: ParserSelector) -> None:
    docs = selector.get_parser("a.pptx").parse(_make_pptx(), ext=".pptx")
    assert docs, "pptx parse produced no documents"
    assert any("office pptx title" in d.page_content for d in docs)
