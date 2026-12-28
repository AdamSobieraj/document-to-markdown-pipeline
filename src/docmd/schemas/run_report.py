"""Data contract for the end-of-run report.

A single, machine-readable summary of one pipeline run. It is a diagnostic
artifact (emitted for operators and alerting), so it must never fail the run:
fields are permissive enough to accept the raw per-file results produced by the
pipeline.
"""

from pydantic import BaseModel, Field


class FileOutcome(BaseModel):
    """Per-file outcome within a run report."""

    file_key: str
    status: str
    error: str | None = None


class RunReport(BaseModel):
    """Aggregate summary of a single pipeline run."""

    total: int = Field(ge=0)
    success: int = Field(ge=0)
    empty: int = Field(ge=0)
    error: int = Field(ge=0)
    skipped: int = Field(ge=0)
    #: Coarse failure-stage label -> count (e.g. ``"Office→PDF conversion failed"``).
    error_breakdown: dict[str, int] = Field(default_factory=dict)
    duration_seconds: float = Field(ge=0)
    finished_at: str
    files: list[FileOutcome] = Field(default_factory=list)
