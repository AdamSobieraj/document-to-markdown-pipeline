"""Process exit codes and the rule that maps a run's outcome to one.

A batch CLI has a small, well-defined contract so that a scheduler (e.g. a
Kubernetes Job/CronJob) can tell apart:

  * a completed run that made progress,
  * a run that failed outright,
  * a misconfigured start, and
  * an interrupted run (e.g. a SIGTERM from a pod termination).

The default (soft) mode treats a partial run that made *any* progress as a
success — the failed files are recoverable by re-running, because completed
outputs are skipped when ``pipeline.skip_existing`` is on. ``--strict`` makes
any per-file failure a hard failure instead. :func:`resolve_exit_code` is pure,
so the mapping is unit-testable without starting the pipeline.
"""

EXIT_OK = 0  # completed; soft mode also covers a partial run with >=1 success
EXIT_FAILED = 1  # no progress (nothing succeeded, something failed) or a systemic error
EXIT_CONFIG = 2  # the pipeline could not be configured
EXIT_INTERRUPTED = 3  # stop signal received (SIGTERM/SIGINT); safe to re-run


def resolve_exit_code(*, success: int, errors: int, empty: int = 0, strict: bool = False) -> int:
    """Map a run's per-file outcome to a process exit code.

    Args:
        success: number of files that succeeded.
        errors: number of files that errored.
        empty: number of files that produced no documents (extraction degraded
            to zero output, e.g. a total vision/LLM outage). These are treated
            as failures for the purpose of deciding whether the run made any
            progress, but they are recoverable by a re-run.
        strict: when True, any per-file failure (error or empty) is a hard failure.

    Returns:
        ``EXIT_OK`` or ``EXIT_FAILED``.
    """
    failed = errors + empty
    if strict and failed > 0:
        return EXIT_FAILED
    if failed > 0 and success == 0:
        return EXIT_FAILED
    return EXIT_OK
