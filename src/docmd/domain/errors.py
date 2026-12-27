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
