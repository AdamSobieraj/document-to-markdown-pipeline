"""Tracing port (hexagonal boundary): span-based observation of a pipeline run.

``docmd`` is a batch job — there is no request/response boundary to trace, so
observation is modelled as *spans*: a parent span for the whole run and a child
span per file. Implementations live in ``adapters/observability/`` (an
OpenTelemetry/OTLP adapter) and, when tracing is disabled (the default), a
cheap no-op absorbs every call so span call-sites stay unconditional.

Swapping the backend (OpenTelemetry, a different exporter, nothing at all) is
an adapter change plus config (``observability.tracing.*``), nothing else.

This module stays free of infrastructure imports: it defines only the port and
its contract. Span names and attributes carry **no PII** — file keys are paths,
never document content (CLAUDE.md: never log sensitive content).
"""

from abc import ABC, abstractmethod


class Span(ABC):
    """A single, still-open tracing span.

    Contract:
        * Implementations are safe to call from any thread (the pipeline runs
          files on a thread pool).
        * :meth:`set_attribute`, :meth:`set_status`, and :meth:`record_exception`
          must never raise — a tracing-backend failure must not break the run.
        * :meth:`end` closes the span; callers end it exactly once (``finally``).
    """

    @abstractmethod
    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        """Attach a structured, non-PII attribute to the span."""

    @abstractmethod
    def set_status(self, ok: bool, message: str = "") -> None:
        """Record the span outcome: success (``ok=True``) or error (``ok=False``).

        ``message`` is a short, human-readable detail (e.g. the file error).
        """

    @abstractmethod
    def record_exception(self, exc: Exception) -> None:
        """Attach an exception event to the span. Must never raise."""

    @abstractmethod
    def end(self) -> None:
        """Close the span and make it eligible for export."""


class Tracer(ABC):
    """Creates spans for the pipeline.

    Parenting is always **explicit** via :meth:`start_span``s ``parent``
    argument (never inferred from thread-local context), because the pipeline
    processes files on a thread pool where ambient context does not cross
    threads. Passing an explicit parent is what keeps per-file spans nested
    under the run span regardless of which worker thread runs them.
    """

    @abstractmethod
    def start_span(self, name: str, *, parent: Span | None = None) -> Span:
        """Start a new span, optionally nested under ``parent``."""

    @abstractmethod
    def shutdown(self) -> None:
        """Flush pending data and release backend resources.

        Must be a safe no-op when the backend is absent or already shut down,
        and must never raise — the entry point calls this in a ``finally`` block.
        """
