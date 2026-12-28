"""Tests for the pure run-report builder and the ``RunReport`` schema."""

import pytest
from pydantic import ValidationError

from docmd.features.convert.run_report import build_run_report
from docmd.schemas.run_report import RunReport


def _mixed_results() -> list[dict[str, object]]:
    return [
        {"file_key": "a.md", "status": "success", "document_count": 1},
        {"file_key": "b.txt", "status": "error", "error": "Failed to save markdown/metadata: disk full"},
        {"file_key": "c.pdf", "status": "error", "error": "Office→PDF conversion failed: HTTP 500"},
        {"file_key": "d.txt", "status": "empty", "error": "No data loaded from source"},
        {"file_key": "e.docx", "status": "skipped"},
    ]


def test_counts_by_status() -> None:
    report = build_run_report(_mixed_results(), duration_seconds=1.5, finished_at="2026-01-01T00:00:00Z")
    assert report.total == 5
    assert report.success == 1
    assert report.error == 2
    assert report.empty == 1
    assert report.skipped == 1


def test_error_breakdown_groups_by_stage() -> None:
    report = build_run_report(_mixed_results(), duration_seconds=0.0, finished_at="t")
    assert report.error_breakdown == {
        "Failed to save markdown/metadata": 1,
        "Office→PDF conversion failed": 1,
        "empty_source": 1,
    }


def test_files_populated_with_errors() -> None:
    report = build_run_report(_mixed_results(), duration_seconds=0.0, finished_at="t")
    by_key = {f.file_key: f for f in report.files}
    assert by_key["b.txt"].status == "error"
    assert "disk full" in (by_key["b.txt"].error or "")
    assert by_key["a.md"].error is None
    assert len(report.files) == 5


def test_empty_results_yields_zero_report() -> None:
    report = build_run_report([], duration_seconds=0.0, finished_at="t")
    assert isinstance(report, RunReport)
    assert report.total == 0
    assert report.success == 0
    assert report.error == 0
    assert report.empty == 0
    assert report.skipped == 0
    assert report.error_breakdown == {}
    assert report.files == []


def test_schema_rejects_negative_counts() -> None:
    with pytest.raises(ValidationError):
        RunReport(total=-1, success=0, empty=0, error=0, skipped=0, duration_seconds=0.0, finished_at="t")
