"""Graceful-shutdown primitive: a process-wide "please stop" latch.

A scheduler (or the operator) may signal the running CLI — SIGTERM from a pod
termination, SIGINT from Ctrl-C. Rather than crashing mid-write, the pipeline
cooperatively stops **between files**: the signal handler sets a flag, and the
processing loop checks it before each file and raises
:class:`docmd.domain.errors.PipelineInterruptedError`. Because outputs are
written per file and (optionally) skipped when already present, a re-run
resumes where the interrupted run stopped.

This module is pure logic; the OS signal wiring is deliberately small and is a
no-op when it cannot be installed (a non-main thread), so library/test callers
never crash.
"""

import signal
import threading
from types import FrameType


class StopFlag:
    """Thread-safe "stop requested" latch (set it, read it, reset it)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stopped = False

    def stop(self) -> None:
        """Request a stop. Idempotent."""
        with self._lock:
            self._stopped = True

    @property
    def is_stopped(self) -> bool:
        """True once :meth:`stop` has been called (until :meth:`reset`)."""
        with self._lock:
            return self._stopped

    def reset(self) -> None:
        """Clear the latch (used by tests)."""
        with self._lock:
            self._stopped = False


def install_signal_handlers(flag: StopFlag) -> None:
    """Install SIGTERM/SIGINT handlers that set ``flag``.

    ``signal.signal`` may only be called from the main thread (a Python
    limitation); from any other thread this is a no-op rather than an error.
    """
    if threading.current_thread() is not threading.main_thread():
        return

    def _handler(_signum: int, _frame: FrameType | None) -> None:
        flag.stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _handler)
