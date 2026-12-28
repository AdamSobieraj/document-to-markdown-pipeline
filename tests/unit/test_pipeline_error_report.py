"""Pipeline wiring of the ``ErrorReporter`` port.

A failed file is reported to the injected reporter (with its ``file_key``); a
successful file is not; and a failing reporter backend never breaks the run.
All cases drive the public ``process_all_files`` API with fakes.
"""

from collections.abc import Mapping
from typing import Any

from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.ports.errors import ErrorReporter
from tests.fakes.fakes import FakeDataLoader, FakeDataSaver, FakeErrorReporter


class _RaisingReporter(ErrorReporter):
    """A rogue reporter that violates the port contract by raising."""

    def __init__(self) -> None:
        self.calls = 0

    def report_error(
        self,
        message: str,
        *,
        error: BaseException | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        self.calls += 1
        raise RuntimeError("rogue reporter")


def _converter(*, error_reporter: ErrorReporter | None, fail_save: bool) -> MarkDownConverter:
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader({"general/note.txt": b"plain note body"}),
        saver=FakeDataSaver(fail_on_save_markdown=fail_save),
        parser_selector=ParserSelector(),
        error_reporter=error_reporter,
    )


def test_failed_file_is_reported() -> None:
    reporter = FakeErrorReporter()
    conv = _converter(error_reporter=reporter, fail_save=True)

    results = conv.process_all_files()

    assert results[0]["status"] == "error"
    assert len(reporter.reports) == 1
    assert reporter.reports[0]["file_key"] == "general/note.txt"


def test_successful_file_is_not_reported() -> None:
    reporter = FakeErrorReporter()
    conv = _converter(error_reporter=reporter, fail_save=False)

    results = conv.process_all_files()

    assert results[0]["status"] == "success"
    assert reporter.reports == []


def test_failing_reporter_backend_does_not_break_the_run() -> None:
    reporter = FakeErrorReporter(fail_delivery=True)
    conv = _converter(error_reporter=reporter, fail_save=True)

    results = conv.process_all_files()  # must not raise even though the backend is down

    assert results[0]["status"] == "error"
    assert reporter.delivery_failures == 1


def test_no_reporter_wired_is_a_noop() -> None:
    conv = _converter(error_reporter=None, fail_save=True)

    results = conv.process_all_files()  # must not raise with no reporter at all

    assert results[0]["status"] == "error"


def test_rogue_raising_reporter_does_not_break_the_run() -> None:
    """Even a reporter that violates the 'never raises' contract is contained."""
    reporter = _RaisingReporter()
    conv = _converter(error_reporter=reporter, fail_save=True)

    results = conv.process_all_files()  # must not raise despite the rogue reporter

    assert results[0]["status"] == "error"
    assert reporter.calls == 1
