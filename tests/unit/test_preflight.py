"""Tests for FileStructureValidator (pure pre-flight checks)."""

import pytest

from docmd.config import PreflightSettings
from docmd.domain.errors import PreFlightValidationError
from docmd.domain.preflight_checks import DEFAULT_FORMAT_CHECKS, parse_format_checks, parse_hex_bytes
from docmd.features.convert.preflight import FileStructureValidator


class FakeLoader:
    """In-memory loader stub keyed by a single file (``notes.md``)."""

    def __init__(self, size: int, sample: bytes = b"") -> None:
        self._size = size
        self._sample = sample

    def get_file_size(self, key: str) -> int:
        return self._size

    def load_sample(self, key: str, num_bytes: int) -> bytes:
        return self._sample[:num_bytes]


KEYS = ["notes.md"]


def _validator(size: int, sample: bytes = b"", *, settings: PreflightSettings | None = None) -> FileStructureValidator:
    return FileStructureValidator(FakeLoader(size, sample), max_file_size_mb=100, settings=settings)


def test_ok_text_file_passes() -> None:
    _validator(1024, b"hello world").validate_all(KEYS)  # must not raise


def test_empty_file_fails() -> None:
    with pytest.raises(PreFlightValidationError) as exc:
        _validator(0).validate_all(KEYS)
    assert exc.value.issues == [("notes.md", "empty_file", "File is empty (0 bytes)")]


def test_oversized_file_fails() -> None:
    with pytest.raises(PreFlightValidationError) as exc:
        _validator(200 * 1024 * 1024, b"x").validate_all(KEYS)
    assert exc.value.issues[0][1] == "file_too_large"
    assert "200.0 MB" in exc.value.issues[0][2]
    assert "100 MB" in exc.value.issues[0][2]


def test_invalid_pdf_magic_fails() -> None:
    v = _validator(100, b"NOT-PDF-HEADER")
    with pytest.raises(PreFlightValidationError) as exc:
        v.validate_all(["doc.pdf"])
    assert exc.value.issues[0][1] == "invalid_format"
    assert "%PDF" in exc.value.issues[0][2]


def test_valid_pdf_magic_passes() -> None:
    _validator(100, b"%PDF-1.7").validate_all(["doc.pdf"])  # no raise


def test_zip_file_bad_header_fails() -> None:
    with pytest.raises(PreFlightValidationError) as exc:
        _validator(100, b"NOT-A-ZIP").validate_all(["doc.docx"])
    assert exc.value.issues[0][1] == "invalid_format"
    assert "ZIP" in exc.value.issues[0][2]


def test_zip_file_valid_header_passes() -> None:
    _validator(100, b"PK\x03\x04").validate_all(["doc.docx"])  # no raise


def test_text_file_with_invalid_utf8_fails() -> None:
    with pytest.raises(PreFlightValidationError) as exc:
        _validator(100, b"\xff\xfe\x00bad").validate_all(KEYS)
    assert exc.value.issues[0][1] == "invalid_format"
    assert "UTF-8" in exc.value.issues[0][2]


def test_empty_sample_size_disables_text_check() -> None:
    settings = PreflightSettings(max_text_sample_bytes=0)
    _validator(100, b"\xff\xfe", settings=settings).validate_all(KEYS)  # no raise


def test_multiple_issues_all_reported() -> None:
    sizes = {"empty.md": 0, "big.pdf": 500 * 1024 * 1024}
    loader = type(
        "MultiLoader",
        (),
        {
            "get_file_size": lambda self, key: sizes[key],
            "load_sample": lambda self, key, n: b"",
        },
    )()
    v = FileStructureValidator(loader, max_file_size_mb=100)  # type: ignore[arg-type]
    with pytest.raises(PreFlightValidationError) as exc:
        v.validate_all(["empty.md", "big.pdf"])
    assert {i[0] for i in exc.value.issues} == {"empty.md", "big.pdf"}


def test_error_message_contains_all_issues() -> None:
    with pytest.raises(PreFlightValidationError) as exc:
        _validator(0).validate_all(KEYS)
    message = str(exc.value)
    assert "notes.md" in message
    assert "empty_file" in message


# ---------------------------------------------------------------------------
# preflight_checks helpers
# ---------------------------------------------------------------------------


def test_parse_hex_bytes() -> None:
    assert parse_hex_bytes("504b0304") == b"PK\x03\x04"
    assert parse_hex_bytes("25504446") == b"%PDF"


def test_parse_format_checks() -> None:
    checks = parse_format_checks(DEFAULT_FORMAT_CHECKS)
    assert checks[".pdf"] == "pdf"
    assert checks[".docx"] == "zip"
    assert checks[".xlsx"] == "zip"
    assert checks[".pptx"] == "zip"
    assert checks[".txt"] == "text"
    assert checks[".json"] == "text"


def test_parse_format_checks_ignores_malformed() -> None:
    assert parse_format_checks("garbage;pdf=.pdf") == {".pdf": "pdf"}
