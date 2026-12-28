"""Unit tests for the exit-code contract (pure logic, no I/O)."""

from docmd.shared.exit_codes import (
    EXIT_CONFIG,
    EXIT_FAILED,
    EXIT_INTERRUPTED,
    EXIT_OK,
    resolve_exit_code,
)


def test_constants_are_distinct() -> None:
    assert EXIT_OK == 0
    assert EXIT_FAILED == 1
    assert EXIT_CONFIG == 2
    assert EXIT_INTERRUPTED == 3
    assert len({EXIT_OK, EXIT_FAILED, EXIT_CONFIG, EXIT_INTERRUPTED}) == 4


def test_clean_run_is_ok() -> None:
    assert resolve_exit_code(success=3, errors=0) == EXIT_OK


def test_soft_mode_partial_success_is_ok() -> None:
    # Made progress -> success, even with failures (recoverable by re-run).
    assert resolve_exit_code(success=2, errors=1) == EXIT_OK


def test_soft_mode_no_progress_with_errors_is_failure() -> None:
    assert resolve_exit_code(success=0, errors=2) == EXIT_FAILED


def test_strict_mode_any_error_is_failure() -> None:
    assert resolve_exit_code(success=5, errors=1, strict=True) == EXIT_FAILED


def test_strict_mode_clean_run_is_ok() -> None:
    assert resolve_exit_code(success=5, errors=0, strict=True) == EXIT_OK


def test_run_with_only_empty_files_is_failure() -> None:
    # A total extraction outage degrades files to "empty", not "error" —
    # the run still made no progress and must not exit 0.
    assert resolve_exit_code(success=0, errors=0, empty=3) == EXIT_FAILED


def test_soft_mode_empty_files_with_progress_is_ok() -> None:
    # Made progress -> success; the empty files are recoverable by a re-run.
    assert resolve_exit_code(success=2, errors=0, empty=1) == EXIT_OK


def test_strict_mode_empty_files_are_failures() -> None:
    assert resolve_exit_code(success=5, errors=0, empty=1, strict=True) == EXIT_FAILED
