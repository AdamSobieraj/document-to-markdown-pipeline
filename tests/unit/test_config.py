"""Unit tests for ``docmd.config`` (env layer, incl. ``APP__*`` overrides)."""

import os

import pytest

from docmd.config import Settings
from docmd.config_loader import apply_env_overrides


@pytest.fixture(autouse=True)
def _clean_app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure leftover ``APP__*`` variables from the environment don't leak in."""
    for key in list(os.environ):
        if key.startswith("APP__"):
            monkeypatch.delenv(key, raising=False)


def test_app_overrides_preserve_the_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """``apply_env_overrides`` only accepts keys that keep the ``APP__`` prefix."""
    monkeypatch.setenv("APP__CONVERSION__OFFICE_TO_PDF", "false")
    assert Settings().app_overrides == {"APP__CONVERSION__OFFICE_TO_PDF": "false"}


def test_app_overrides_reach_the_merged_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: stripped keys were silently dropped by the config loader."""
    monkeypatch.setenv("APP__CHUNKING__MAX_FILE_SIZE_MB", "99")
    data: dict[str, object] = {"chunking": {"max_file_size_mb": 50}}
    apply_env_overrides(data, Settings().app_overrides)
    assert data["chunking"]["max_file_size_mb"] == "99"


def test_no_app_env_means_empty_overrides() -> None:
    assert Settings().app_overrides == {}
