"""No-op tracing span, used when no real tracer is wired.

The pipeline emits spans unconditionally; when tracing is disabled (the default)
this span absorbs every call so the hot path stays a cheap no-op with zero
dependency on a tracing backend. This is pure, cross-cutting logic (no
infrastructure imports), hence ``shared/`` rather than ``adapters/`` — and the
feature may import it without crossing the adapter boundary.
"""

from docmd.ports.tracing import Span


class NoopSpan(Span):
    """A span that records nothing; satisfies the :class:`Span` contract cheaply."""

    def set_attribute(self, key: str, value: str | int | float | bool) -> None:
        return None

    def set_status(self, ok: bool, message: str = "") -> None:
        return None

    def record_exception(self, exc: Exception) -> None:
        return None

    def end(self) -> None:
        return None
