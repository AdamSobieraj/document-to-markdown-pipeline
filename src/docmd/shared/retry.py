"""Retry with exponential backoff + full jitter (pure, dependency-free).

Per CLAUDE.md, retry lives in the **adapter** layer and keys off
:class:`docmd.domain.errors.TransientError`. This module is pure logic: the
sleep, the random source and the retryable predicate are all injected, so the
behavior is fully testable without any I/O or wall-clock dependency (a
``Clock``-like seam; the adapters pass ``time.sleep`` in production and a
no-op in tests).
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RetrySettings:
    """Tuning for :func:`call_with_retry`. ``max_attempts`` counts the first try.

    A value of ``max_attempts <= 1`` means "single attempt, no retry" — the
    safe default when an operator wants the pre-resilience behavior back.
    """

    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 15.0
    jitter: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be >= base_delay_seconds")

    @property
    def enabled(self) -> bool:
        """True when more than one attempt will be made."""
        return self.max_attempts > 1


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay_seconds: float,
    max_delay_seconds: float,
    jitter: bool,
    rng: random.Random,
) -> float:
    """Delay before the retry that follows the failed ``attempt`` (0-based).

    Exponential backoff (``base * 2**attempt``) capped at ``max_delay_seconds``;
    "full jitter" (``cap * uniform(0, 1)``) when ``jitter`` is set, which
    de-correlates concurrent clients (CLAUDE.md: "exponential backoff + jitter").
    """
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    cap = min(max_delay_seconds, base_delay_seconds * (2**attempt))
    if not jitter:
        return cap
    return cap * rng.random()


def call_with_retry[T](
    fn: Callable[[], T],
    *,
    settings: RetrySettings,
    retryable: Callable[[BaseException], bool],
    sleep_fn: Callable[[float], None] | None = None,
    rng: random.Random | None = None,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> T:
    """Call ``fn`` until it succeeds or the attempts are exhausted.

    ``fn`` is retried while ``retryable(exc)`` is true. Any exception for which
    ``retryable`` is false (e.g. a 4xx client error) is raised immediately, so
    non-retryable failures are not wasted across attempts. Once ``max_attempts``
    is reached the last exception is re-raised.

    Args:
        fn: The zero-argument callable to invoke (one attempt).
        settings: Attempt count, delay base/cap, and jitter toggle.
        retryable: Predicate deciding whether a given exception is worth retrying.
        sleep_fn: Delay provider (defaults to :func:`time.sleep`); injectable for tests.
        rng: Random source for jitter (injectable for deterministic tests).
        on_retry: Optional ``(attempt, exception, delay)`` hook (logging/telemetry).

    Returns:
        Whatever ``fn`` returns on a successful attempt.

    Raises:
        Exception: The first non-retryable exception, or the last exception once
            all attempts have been spent.
    """
    sleeper = sleep_fn if sleep_fn is not None else time.sleep
    source = rng if rng is not None else random.Random()
    last_exc: BaseException | None = None

    for attempt in range(settings.max_attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retry decision is delegated to `retryable`
            last_exc = exc
            if not retryable(exc):
                raise
            if attempt == settings.max_attempts - 1:
                break
            delay = compute_backoff_delay(
                attempt,
                base_delay_seconds=settings.base_delay_seconds,
                max_delay_seconds=settings.max_delay_seconds,
                jitter=settings.jitter,
                rng=source,
            )
            if on_retry is not None:
                on_retry(attempt + 1, exc, delay)
            sleeper(delay)

    assert last_exc is not None  # exhausted the loop via `break`
    raise last_exc
