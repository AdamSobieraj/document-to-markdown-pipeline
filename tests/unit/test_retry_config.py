"""Tests for reading retry tuning from the profiled config (composition root)."""

from docmd.bootstrap import _build_retry_settings
from docmd.config_loader import ProfiledConfig


def test_retry_settings_defaults_when_absent() -> None:
    rs = _build_retry_settings(ProfiledConfig({}))
    assert rs.max_attempts == 3
    assert rs.base_delay_seconds == 0.5
    assert rs.max_delay_seconds == 15.0
    assert rs.jitter is True


def test_retry_settings_reads_config() -> None:
    rs = _build_retry_settings(
        ProfiledConfig(
            {
                "retry": {
                    "max_attempts": 5,
                    "base_delay_seconds": 1.0,
                    "max_delay_seconds": 30.0,
                    "jitter": False,
                }
            }
        )
    )
    assert rs.max_attempts == 5
    assert rs.base_delay_seconds == 1.0
    assert rs.max_delay_seconds == 30.0
    assert rs.jitter is False


def test_retry_settings_can_disable_retries() -> None:
    rs = _build_retry_settings(ProfiledConfig({"retry": {"max_attempts": 1}}))
    assert rs.max_attempts == 1
    assert rs.enabled is False
