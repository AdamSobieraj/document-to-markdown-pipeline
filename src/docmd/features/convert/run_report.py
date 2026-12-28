"""Pure builder for the end-of-run report (no I/O, no clock — fully testable).

The pipeline emits per-file result dicts; this module folds them into a single
structured :class:`~docmd.schemas.run_report.RunReport`. The caller supplies
``finished_at`` and ``duration_seconds`` so the "now" and elapsed-time concerns
stay outside this pure function (CLAUDE.md: "now" comes from the caller/clock,
not from feature logic reaching for ``datetime.now()``).
"""

from collections.abc import Iterable, Mapping
from typing import Any

from docmd.schemas.run_report import FileOutcome, RunReport


def _reason_for(result: Mapping[str, Any]) -> str:
    """A stable, coarse label for a non-success outcome.

    The pipeline prefixes each error with a stable stage label (e.g.
    ``"Office→PDF conversion failed: ..."``). The label before the first colon
    is used as the breakdown key so operators/alerts can group failures by the
    stage that broke, independent of the underlying vendor message.
    """
    if result.get("status") == "empty":
        return "empty_source"
    error = str(result.get("error") or "unknown")
    if ":" in error:
        return error.split(":", 1)[0].strip()
    return error[:60]


def build_run_report(
    results: Iterable[Mapping[str, Any]],
    *,
    duration_seconds: float,
    finished_at: str,
) -> RunReport:
    """Fold per-file results into one structured :class:`RunReport`."""
    items = list(results)

    success = sum(1 for r in items if r.get("status") == "success")
    empty = sum(1 for r in items if r.get("status") == "empty")
    error = sum(1 for r in items if r.get("status") == "error")
    skipped = sum(1 for r in items if r.get("status") == "skipped")

    breakdown: dict[str, int] = {}
    for r in items:
        if r.get("status") in ("error", "empty"):
            reason = _reason_for(r)
            breakdown[reason] = breakdown.get(reason, 0) + 1

    files = [
        FileOutcome(
            file_key=str(r.get("file_key", "")),
            status=str(r.get("status", "")),
            error=None if r.get("error") is None else str(r.get("error")),
        )
        for r in items
    ]

    return RunReport(
        total=len(items),
        success=success,
        empty=empty,
        error=error,
        skipped=skipped,
        error_breakdown=breakdown,
        duration_seconds=duration_seconds,
        finished_at=finished_at,
        files=files,
    )
