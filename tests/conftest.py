"""Shared test setup.

The package is installed (editable) by ``uv sync`` — no sys.path hacks.
structlog is silenced so test output stays readable.
"""

import logging
import os

import structlog

# Held open for the whole test session (not a context-managed short-lived handle).
_DEVNULL = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 — intentionally long-lived sink


def pytest_configure(config) -> None:  # noqa: ARG001
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.dev.ConsoleRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING),
        logger_factory=structlog.PrintLoggerFactory(file=_DEVNULL),
        cache_logger_on_first_use=True,
    )
