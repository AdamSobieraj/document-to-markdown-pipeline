"""Shared rules for the office→PDF conversion path (pure logic).

DOCX/ODT files are routed through an external converter (Gotenberg) into a
PDF, which then follows the existing PDF (vision) path. These constants and
helpers are the single source of truth for that routing; the feature, the
adapters and the tests all import from here so the extension and naming rules
never diverge.
"""

import os

#: Prefix for PDF artifacts generated from an office file (``raport.docx`` →
#: ``pdfconvert_raport.pdf``).
PDF_CONVERT_PREFIX = "pdfconvert_"

#: File extensions that are converted to PDF before processing.
OFFICE_TO_PDF_EXTENSIONS: frozenset[str] = frozenset({".docx", ".odt"})


def extension_of(file_key: str) -> str:
    """Lowercased extension of a file key/path (including the dot)."""
    return os.path.splitext(file_key)[1].lower()


def is_office_to_pdf(file_key: str, extensions: frozenset[str] = OFFICE_TO_PDF_EXTENSIONS) -> bool:
    """True when ``file_key`` should be routed through the office→PDF path."""
    return extension_of(file_key) in extensions


def is_converted_artifact(file_key: str) -> bool:
    """True when the file is a generated ``pdfconvert_*`` artifact."""
    return os.path.basename(file_key).startswith(PDF_CONVERT_PREFIX)
