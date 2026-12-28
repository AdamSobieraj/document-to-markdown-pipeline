"""structlog-backed error reporter (default adapter).

In a CLI / Kubernetes batch context the "error tracking" backend is the log
stream itself, which the cluster can scrape and page on. This is the default
adapter; swapping for a real tracker (Sentry, an internal error bus, …) means
a new adapter here — zero changes in features.
"""

import contextlib
import sys
from collections.abc import Mapping
from typing import Any

import structlog
from structlog.typing import FilteringBoundLogger

from docmd.ports.errors import FIELD_ERROR, FIELD_ERROR_TYPE, ErrorReporter


class StructlogErrorReporter(ErrorReporter):
    """Reports handled errors as structured ERROR log events.

    Honors the port contract: ``report_error`` never raises. If the configured
    logger fails to emit (a misconfigured renderer, a broken sink), the report
    is degraded to a plain stderr line rather than propagated into the run.
    """

    def __init__(self, logger: FilteringBoundLogger | None = None) -> None:
        # Public attribute so tests can inspect / swap the underlying logger.
        self.logger = logger if logger is not None else structlog.get_logger(__name__)

    def report_error(
        self,
        message: str,
        *,
        error: BaseException | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        fields: dict[str, Any] = dict(context) if context else {}
        if error is not None:
            fields.setdefault(FIELD_ERROR_TYPE, type(error).__name__)
            fields.setdefault(FIELD_ERROR, f"{type(error).__name__}: {error}")
        try:
            self.logger.error(message, **fields)
        except Exception:  # noqa: BLE001 - reporting is best-effort; must never break the run
            self._emit_fallback(message, fields)

    @staticmethod
    def _emit_fallback(message: str, fields: Mapping[str, Any]) -> None:
        """Last-resort sink when the configured logger cannot emit.

        Swallows even a failing stderr write so the port's "never raises"
        contract holds unconditionally.
        """
        with contextlib.suppress(Exception):  # noqa: BLE001 - must keep "never raises" even if stderr fails
            sys.stderr.write(f"[docmd][error] {message} {dict(fields)!r}\n")
