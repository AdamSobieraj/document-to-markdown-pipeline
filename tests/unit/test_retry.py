"""Tests for the pure retry helper (backoff + jitter, injectable clock/rng)."""

import random

import pytest

from docmd.domain.errors import PermanentError, TransientError
from docmd.shared.retry import RetrySettings, call_with_retry, compute_backoff_delay

RNG = random.Random(42)


def test_backoff_is_exponential_and_capped():
    # base=1, cap=10, no jitter -> [1, 2, 4, 8, 10(capped)]
    expected = [1.0, 2.0, 4.0, 8.0, 10.0]
    for attempt, want in enumerate(expected):
        got = compute_backoff_delay(
            attempt,
            base_delay_seconds=1.0,
            max_delay_seconds=10.0,
            jitter=False,
            rng=RNG,
        )
        assert got == pytest.approx(want)


def test_backoff_jitter_stays_within_bounds():
    for _ in range(200):
        got = compute_backoff_delay(
            3,
            base_delay_seconds=1.0,
            max_delay_seconds=10.0,
            jitter=True,
            rng=RNG,
        )
        # cap = min(10, 1 * 2**3) = 8 -> jitter in [0, 8]
        assert 0.0 <= got <= 8.0


def test_backoff_rejects_negative_attempt():
    with pytest.raises(ValueError, match="attempt"):
        compute_backoff_delay(-1, base_delay_seconds=1.0, max_delay_seconds=2.0, jitter=False, rng=RNG)


def test_settings_validation():
    with pytest.raises(ValueError, match="max_attempts"):
        RetrySettings(max_attempts=0)
    with pytest.raises(ValueError, match="base_delay_seconds"):
        RetrySettings(base_delay_seconds=-1)
    with pytest.raises(ValueError, match="max_delay_seconds"):
        RetrySettings(base_delay_seconds=5.0, max_delay_seconds=1.0)


def test_settings_enabled_flag():
    assert RetrySettings(max_attempts=1).enabled is False
    assert RetrySettings(max_attempts=3).enabled is True


def test_success_first_try_no_sleep():
    sleeps: list[float] = []
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        return "ok"

    result = call_with_retry(
        fn, settings=RetrySettings(max_attempts=3), retryable=lambda _: True, sleep_fn=sleeps.append
    )
    assert result == "ok"
    assert calls == 1
    assert sleeps == []


def test_retries_transient_then_succeeds():
    sleeps: list[float] = []
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TransientError("boom")
        return "recovered"

    result = call_with_retry(
        fn,
        settings=RetrySettings(max_attempts=5, jitter=False),
        retryable=lambda e: isinstance(e, TransientError),
        sleep_fn=sleeps.append,
    )
    assert result == "recovered"
    assert calls == 3
    # two retries -> two sleeps: attempt 0 -> 0.5, attempt 1 -> 1.0
    assert sleeps == pytest.approx([0.5, 1.0])


def test_exhausts_attempts_and_reraises_last():
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        raise TransientError(f"fail-{calls}")

    with pytest.raises(TransientError, match="fail-3"):
        call_with_retry(fn, settings=RetrySettings(max_attempts=3), retryable=lambda _: True, sleep_fn=lambda _: None)
    assert calls == 3


def test_non_retryable_raises_immediately():
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        raise PermanentError("bad request")

    with pytest.raises(PermanentError):
        call_with_retry(
            fn,
            settings=RetrySettings(max_attempts=5),
            retryable=lambda e: isinstance(e, TransientError),
            sleep_fn=lambda _: None,
        )
    assert calls == 1  # no wasted attempts


def test_max_attempts_one_is_single_attempt():
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        raise TransientError("x")

    with pytest.raises(TransientError):
        call_with_retry(fn, settings=RetrySettings(max_attempts=1), retryable=lambda _: True, sleep_fn=lambda _: None)
    assert calls == 1


def test_on_retry_hook_reports_attempt_and_delay():
    events: list[tuple[int, float]] = []

    def fn() -> str:
        if not events:
            raise TransientError("first")
        return "ok"

    call_with_retry(
        fn,
        settings=RetrySettings(max_attempts=2, base_delay_seconds=0.25, jitter=False),
        retryable=lambda _: True,
        sleep_fn=lambda _: None,
        on_retry=lambda attempt, exc, delay: events.append((attempt, delay)),
    )
    assert events == [(1, 0.25)]
