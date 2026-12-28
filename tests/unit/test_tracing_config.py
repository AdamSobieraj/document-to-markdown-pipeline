"""Tests for the tracer builder in the composition root (bootstrap).

This is the exact seam the Kubernetes configmap relies on: a profiled-config
value — possibly a *string*, since it may arrive from an ``APP__*`` env
override — maps to a wired tracer, or to ``None`` (the pipeline then emits
no-op spans). The "disabled" cases must hold in a lean environment where the
OpenTelemetry SDK is not installed; only the "enabled" cases require it.
"""

import pytest

from docmd.bootstrap import _build_tracer
from docmd.config_loader import ProfiledConfig
from docmd.ports.tracing import Tracer


def test_tracer_disabled_by_default() -> None:
    """No tracing section at all -> no tracer (lean default, no SDK required)."""
    assert _build_tracer(ProfiledConfig({})) is None


def test_tracer_disabled_when_flag_is_false() -> None:
    cfg = ProfiledConfig({"observability": {"tracing": {"enabled": False}}})
    assert _build_tracer(cfg) is None


def test_tracer_enabled_without_endpoint_is_skipped() -> None:
    """Tracing on but no OTLP endpoint -> skip (never fail the run, no SDK needed)."""
    cfg = ProfiledConfig({"observability": {"tracing": {"enabled": True}}})
    assert _build_tracer(cfg) is None


def test_tracer_enabled_with_endpoint_builds_a_tracer() -> None:
    pytest.importorskip("opentelemetry.sdk")
    cfg = ProfiledConfig(
        {
            "observability": {
                "tracing": {
                    "enabled": True,
                    "endpoint": "http://otel:4318",
                    "service_name": "docmd",
                }
            }
        }
    )
    tracer = _build_tracer(cfg)
    try:
        assert tracer is not None
        assert isinstance(tracer, Tracer)
    finally:
        if tracer is not None:
            tracer.shutdown()


def test_tracer_accepts_string_values_from_env_overrides() -> None:
    """``APP__*`` env overrides arrive as strings; the builder must still parse them."""
    pytest.importorskip("opentelemetry.sdk")
    cfg = ProfiledConfig(
        {
            "observability": {
                "tracing": {
                    "enabled": "true",
                    "endpoint": "http://otel:4318",
                    "sample_ratio": "0.5",
                    "service_name": "docmd",
                }
            }
        }
    )
    tracer = _build_tracer(cfg)
    try:
        assert tracer is not None
        assert isinstance(tracer, Tracer)
    finally:
        if tracer is not None:
            tracer.shutdown()
