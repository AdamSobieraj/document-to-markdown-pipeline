"""Tracing: port contract, no-op span, pipeline wiring, and the OTel adapter.

- the :class:`Span`/:class:`Tracer` port is exercised through the
  ``FakeSpan``/``FakeTracer`` contract fakes;
- the pipeline emits one ``docmd.run`` span with a ``docmd.file`` child per
  file, records a per-file failure, and flushes on
  :meth:`MarkDownConverter.flush`;
- the OpenTelemetry adapter translates port calls into real spans (skipped when
  the optional ``observability`` extra is not installed).
"""

import pytest

from docmd.features.convert.pipeline import MarkDownConverter
from docmd.ports.tracing import Tracer
from docmd.shared.tracing import NoopSpan
from tests.fakes.fakes import FakeDataLoader, FakeDataSaver, FakeSpan, FakeTracer

# ---------------------------------------------------------------------------
# Port contract (fake)
# ---------------------------------------------------------------------------


def test_fake_span_records_attributes_status_and_exception() -> None:
    span = FakeSpan("docmd.file")
    span.set_attribute("docmd.status", "success")
    span.set_attribute("docmd.document_count", 3)
    span.set_status(True)
    span.record_exception(RuntimeError("boom"))
    span.end()

    assert span.attributes == {"docmd.status": "success", "docmd.document_count": 3}
    assert span.status_ok is True
    assert span.exceptions and isinstance(span.exceptions[0], RuntimeError)
    assert span.ended is True


def test_fake_tracer_records_spans_and_shutdown() -> None:
    tracer = FakeTracer()
    root = tracer.start_span("docmd.run")
    tracer.start_span("docmd.file", parent=root)
    tracer.shutdown()

    assert [s.name for s in tracer.spans] == ["docmd.run", "docmd.file"]
    assert tracer.spans[1].parent is tracer.spans[0]
    assert tracer.shutdown_calls == 1


def test_noop_span_is_a_noop() -> None:
    span = NoopSpan()
    # Every port method must be accepted without raising or recording anything.
    span.set_attribute("k", "v")
    span.set_status(False, "msg")
    span.record_exception(RuntimeError("x"))
    span.end()


# ---------------------------------------------------------------------------
# Pipeline wiring
# ---------------------------------------------------------------------------


def _files() -> dict[str, bytes]:
    return {"general/a.txt": b"one", "general/b.txt": b"two", "general/c.txt": b"three"}


def _converter(tracer: Tracer | None, saver: FakeDataSaver) -> MarkDownConverter:
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader(_files()),
        saver=saver,
        tracer=tracer,
    )


class _FailOneSaver(FakeDataSaver):
    """Fails the save for exactly one key, succeeds for the rest."""

    def __init__(self, fail_key: str) -> None:
        super().__init__()
        self._fail_key = fail_key

    def save_markdown(self, file_key: str, content: str) -> str:
        if file_key == self._fail_key:
            raise RuntimeError("selective save failure (fake)")
        return super().save_markdown(file_key, content)


def _run_span(tracer: FakeTracer) -> FakeSpan:
    return next(s for s in tracer.spans if s.name == "docmd.run")


def _file_spans(tracer: FakeTracer) -> list[FakeSpan]:
    return [s for s in tracer.spans if s.name == "docmd.file"]


def test_run_span_is_opened_and_closed() -> None:
    tracer = FakeTracer()
    conv = _converter(tracer, FakeDataSaver())
    conv.process_all_files()

    run = _run_span(tracer)
    assert run.parent is None
    assert run.ended is True
    assert run.status_ok is True  # all files succeeded
    assert run.attributes.get("docmd.total_files") == 3


def test_one_file_span_per_file_parented_under_run() -> None:
    tracer = FakeTracer()
    conv = _converter(tracer, FakeDataSaver())
    conv.process_all_files()

    run = _run_span(tracer)
    files = _file_spans(tracer)
    assert len(files) == 3
    assert all(f.parent is run for f in files)
    assert all(f.ended for f in files)


def test_failed_file_span_records_error_and_exception() -> None:
    tracer = FakeTracer()
    conv = _converter(tracer, _FailOneSaver("general/b.txt"))
    results = conv.process_all_files()

    by_key = {r["file_key"]: r for r in results}
    assert by_key["general/b.txt"]["status"] == "error"

    # The run span reflects the failed file.
    run = _run_span(tracer)
    assert run.status_ok is False

    failed = next(f for f in _file_spans(tracer) if f.attributes.get("docmd.file_key") == "general/b.txt")
    assert failed.status_ok is False
    assert failed.status_message, "the failed span must carry an error message"
    assert failed.exceptions, "the failed span must record an exception event"

    succeeded = next(f for f in _file_spans(tracer) if f.attributes.get("docmd.file_key") == "general/a.txt")
    assert succeeded.status_ok is True
    assert not succeeded.exceptions


def test_no_tracer_wired_is_a_noop() -> None:
    conv = _converter(None, FakeDataSaver())
    results = conv.process_all_files()
    assert all(r["status"] == "success" for r in results)


def test_flush_shuts_down_the_tracer() -> None:
    tracer = FakeTracer()
    conv = _converter(tracer, FakeDataSaver())
    conv.flush()
    assert tracer.shutdown_calls == 1


def test_flush_is_safe_without_a_tracer() -> None:
    conv = _converter(None, FakeDataSaver())
    conv.flush()  # must not raise


# ---------------------------------------------------------------------------
# OpenTelemetry adapter (real SDK; skipped when the extra is not installed)
# ---------------------------------------------------------------------------


def test_otel_adapter_translates_port_calls_to_spans() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from docmd.adapters.observability.otel_tracer import OtelTracer

    exporter = InMemorySpanExporter()
    tracer = OtelTracer("docmd-test", exporter=exporter)
    run = tracer.start_span("docmd.run")
    run.set_attribute("docmd.total_files", 2)
    file_span = tracer.start_span("docmd.file", parent=run)
    file_span.set_attribute("docmd.file_key", "general/a.txt")
    file_span.set_status(True)
    file_span.end()
    run.set_status(True)
    run.end()
    tracer.shutdown()

    finished = {s.name: s for s in exporter.get_finished_spans()}
    assert set(finished) == {"docmd.run", "docmd.file"}
    assert finished["docmd.run"].attributes["docmd.total_files"] == 2
    assert finished["docmd.file"].attributes["docmd.file_key"] == "general/a.txt"
    # Parenting survives the port boundary.
    assert finished["docmd.file"].parent is not None
    assert finished["docmd.file"].parent.span_id == finished["docmd.run"].context.span_id
    assert finished["docmd.file"].context.trace_id == finished["docmd.run"].context.trace_id


def test_otel_adapter_records_error_status_and_exception() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from docmd.adapters.observability.otel_tracer import OtelTracer

    exporter = InMemorySpanExporter()
    tracer = OtelTracer("docmd-test", exporter=exporter)
    span = tracer.start_span("docmd.file")
    span.record_exception(RuntimeError("boom"))
    span.set_status(False, "boom")
    span.end()
    tracer.shutdown()

    finished = exporter.get_finished_spans()
    assert len(finished) == 1
    assert finished[0].status.status_code == otel_trace.StatusCode.ERROR
    assert any(e.name == "exception" for e in finished[0].events)
