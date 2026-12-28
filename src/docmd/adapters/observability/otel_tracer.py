"""OpenTelemetry-backed implementation of the :class:`~docmd.ports.tracing.Tracer` port.

This adapter requires the optional ``observability`` extra (``opentelemetry-*``).
It is imported **lazily** by the composition root (``bootstrap``) only when
``observability.tracing.enabled`` is set, so the lean default image never pulls
in OpenTelemetry.

Design notes:
    * Spans are emitted through the :class:`~docmd.ports.tracing.Span` port, so
      the pipeline never imports OpenTelemetry directly (the adapter boundary).
    * Parenting is explicit (``parent=``), not thread-local: under the
      pipeline's thread pool, per-file spans are nested under the run span by
      passing the parent span's context, which is safe across threads.
    * The ``TracerProvider`` (and its span processors) is owned here and
      released on :meth:`OtelTracer.shutdown`.
"""

from opentelemetry import trace as otel_trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Status, StatusCode

from docmd.ports.tracing import Span, Tracer


class OtelSpan(Span):
    """Wrap a live OpenTelemetry span behind the :class:`Span` port."""

    def __init__(self, span: otel_trace.Span) -> None:
        self._span = span

    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        self._span.set_attribute(key, value)

    def set_status(self, ok: bool, message: str = "") -> None:
        code = StatusCode.OK if ok else StatusCode.ERROR
        self._span.set_status(Status(code, message or None))

    def record_exception(self, exc: Exception) -> None:
        self._span.record_exception(exc)

    def end(self) -> None:
        self._span.end()


class OtelTracer(Tracer):
    """Emit pipeline spans to an OpenTelemetry backend.

    Args:
        service_name: The ``service.name`` resource (e.g. ``docmd``).
        endpoint: OTLP/HTTP collector endpoint (``http://host:4318/v1/traces``).
            When omitted, spans are still created (and in-process consumers can
            read them) but not exported over the network.
        headers: Optional OTLP request headers (e.g. auth for the collector).
        sample_ratio: ``1.0`` traces every run; lower it to thin very high-volume
            batch jobs deterministically by trace id.
        exporter: Pre-built exporter for tests / custom wiring. When set, it is
            installed with a :class:`SimpleSpanProcessor` (immediate, no batching).
    """

    def __init__(
        self,
        service_name: str,
        *,
        endpoint: str | None = None,
        headers: dict[str, str] | None = None,
        sample_ratio: float = 1.0,
        exporter: SpanExporter | None = None,
    ) -> None:
        resource = Resource.create({"service.name": service_name})
        self._provider = TracerProvider(resource=resource, sampler=TraceIdRatioBased(sample_ratio))
        if exporter is not None:
            self._provider.add_span_processor(SimpleSpanProcessor(exporter))
        elif endpoint is not None:
            self._provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=dict(headers or {})))
            )
        self._tracer = self._provider.get_tracer(f"docmd.{service_name}")

    def start_span(self, name: str, *, parent: Span | None = None) -> Span:
        # Only an OtelSpan (created by this tracer) carries an OTel span to parent
        # under; any other parent degrades to a root span rather than raising.
        context = otel_trace.set_span_in_context(parent._span) if isinstance(parent, OtelSpan) else None
        return OtelSpan(self._tracer.start_span(name, context=context))

    def shutdown(self) -> None:
        # Best-effort per the port contract: a backend error here must not break
        # the process exit (the entry point calls this in a ``finally`` block).
        try:
            self._provider.shutdown()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            return None
