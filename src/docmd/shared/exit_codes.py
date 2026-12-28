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


def resolve_exit_code(*, success: int, errors: int, strict: bool = False) -> int:
    """Map a run's per-file outcome to a process exit code.

    Args:
        success: number of files that succeeded.
        errors: number of files that errored.
        strict: when True, any per-file error is a hard failure.

    Returns:
        ``EXIT_OK`` or ``EXIT_FAILED``.
    """
    if strict and errors > 0:
        return EXIT_FAILED
    if errors > 0 and success == 0:
        return EXIT_FAILED
    return EXIT_OK
