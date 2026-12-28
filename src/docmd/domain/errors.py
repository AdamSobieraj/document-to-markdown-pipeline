"""Domain errors for the document conversion pipeline.

Services raise these; adapters translate vendor/library exceptions into
them at the boundary; the CLI maps them to exit codes.
"""


class PipelineError(Exception):
    """Base class for all domain errors in the pipeline."""


class ConfigurationError(PipelineError):
    """The pipeline was started with missing or invalid configuration."""


class NotFoundError(PipelineError):
    """A requested object (bucket key, file) does not exist in the source."""


class UnauthorizedError(PipelineError):
    """The source rejected the credentials or the caller is not allowed to act."""


class TransientError(PipelineError):
    """A retryable failure of a storage or network backend."""


class PermanentError(PipelineError):
    """A non-retryable failure of a backend (e.g. a client error).

    Distinct from :class:`TransientError` so that retry logic (which keys off
    ``TransientError``) does not waste attempts on a request that will not
    succeed on retry.
    """


class PreFlightValidationError(PipelineError):
    """One or more files failed pre-flight integrity checks.

    Attributes:
        issues: ``(file_key, check_name, detail)`` tuples for every failure.
    """

    def __init__(self, issues: list[tuple[str, str, str]]) -> None:
        self.issues = issues
        lines = [f"Pre-flight validation failed for {len(issues)} file(s):"]
        lines.extend(f"  - {key}: {check} -- {detail}" for key, check, detail in issues)
        super().__init__("\n".join(lines))


class PipelineInterruptedError(PipelineError):
    """The run was asked to stop gracefully (e.g. a SIGTERM pod termination).

    Distinct from a per-file failure: the run is safe to re-run, and with
    ``pipeline.skip_existing`` a re-run resumes from where it stopped (already
    written outputs are skipped).
    """
