"""Contract tests for the ``ErrorReporter`` port.

The same behavioral assertions run against every implementation: the in-memory
fake and the structlog-backed adapter. An implementation that passes this
suite is interchangeable at the port boundary.

Headline contract: ``report_error`` must never raise, even when the underlying
delivery fails — a dead error backend must not break a conversion run.
"""

import pytest

from docmd.adapters.errors.structlog_reporter import StructlogErrorReporter
from docmd.ports.errors import FIELD_ERROR, FIELD_ERROR_TYPE, ErrorReporter
from tests.fakes.fakes import FakeErrorReporter


class _RecordingLogger:
    """structlog stand-in that records ``error()`` calls instead of emitting."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object]]] = []

    def error(self, message: str, **fields: object) -> None:
        self.records.append((message, dict(fields)))


class _RaisingLogger:
    """structlog stand-in whose ``error()`` always fails (a broken sink)."""

    def error(self, *args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated logger failure")


@pytest.fixture(params=["fake", "structlog"])
def reporter(request) -> ErrorReporter:
    if request.param == "fake":
        return FakeErrorReporter()
    return StructlogErrorReporter(logger=_RecordingLogger())


def _last_report(reporter: ErrorReporter) -> dict[str, object]:
    """The most recent report, normalized to a flat ``{field: value}`` view."""
    if isinstance(reporter, FakeErrorReporter):
        return reporter.reports[-1]
    message, fields = reporter.logger.records[-1]  # noqa: SLF001 - inspect the injected stub
    return {"message": message, **fields}


def test_implements_port(reporter: ErrorReporter) -> None:
    assert isinstance(reporter, ErrorReporter)


def test_reports_message_and_context(reporter: ErrorReporter) -> None:
    reporter.report_error("File processing failed", context={"file_key": "general/a.txt", "stage": "save"})
    report = _last_report(reporter)
    assert report["message"] == "File processing failed"
    assert report["file_key"] == "general/a.txt"
    assert report["stage"] == "save"


def test_reports_exception_fields(reporter: ErrorReporter) -> None:
    reporter.report_error("Parse failed", error=ValueError("boom"), context={"file_key": "general/a.txt"})
    report = _last_report(reporter)
    assert report[FIELD_ERROR_TYPE] == "ValueError"
    assert "boom" in str(report[FIELD_ERROR])


def test_never_raises_on_delivery_failure() -> None:
    """A delivery failure must degrade, never propagate into the caller."""
    fake = FakeErrorReporter(fail_delivery=True)
    fake.report_error("x", context={"file_key": "k"})  # must not raise
    assert fake.delivery_failures == 1
    assert fake.reports == []

    adapter = StructlogErrorReporter(logger=_RaisingLogger())
    adapter.report_error("x", error=RuntimeError("e"), context={"file_key": "k"})  # must not raise
