"""Error reporting port (hexagonal boundary).

A port for reporting *handled* errors to an observability / alerting backend
so operators can page on failures. Implementations must be best-effort and
never propagate into the pipeline (a dead error backend must not fail a
conversion job). Swapping the backend (structured logs, an error-tracker SDK,
an internal bus) is an adapter change plus config, nothing else.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

# Derived event fields every implementation must emit when an exception is
# provided, so downstream alerting can rely on stable key names (CLAUDE.md:
# keys defined in one place per domain, not scattered literals).
FIELD_ERROR = "error"  # "<ExceptionType>: <message>"
FIELD_ERROR_TYPE = "error_type"  # "<ExceptionType>"


class ErrorReporter(ABC):
    """Interface for reporting handled errors (alerting / error tracking).

    Contract:
        * ``report_error`` must never raise — a delivery failure is degraded
          (e.g. written to stderr) but must not propagate into the pipeline.
        * When an ``error`` exception is provided, the fields ``error`` and
          ``error_type`` (see the module constants above) must be included.
    """

    @abstractmethod
    def report_error(
        self,
        message: str,
        *,
        error: BaseException | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        """Report a handled error.

        Args:
            message: Short, human-readable description of what failed.
            error: The exception that caused the failure, if any.
            context: Structured context (e.g. ``file_key``, ``stage``).

        This method is best-effort and must not raise.
        """
