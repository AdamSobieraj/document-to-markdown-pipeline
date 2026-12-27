"""Profiled configuration loading (pure logic).

Precedence (low → high):

    default.yaml < <profile>.yaml < ``APP__SECTION__KEY`` env overrides < CLI overrides

This module performs **no** environment access itself: the environment is
captured in :mod:`docmd.config` and passed in here, which keeps the loader
pure and unit-testable. It also never logs secrets — only profile names,
paths and override key paths.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import structlog
import yaml

from docmd.domain.errors import ConfigurationError

logger = structlog.get_logger(__name__)

ENV_OVERRIDE_PREFIX = "APP__"
DEFAULT_PROFILE = "default"


def resolve_profile(cli_profile: str | None, env_profile: str | None) -> str:
    """Profile resolution order: CLI argument > ``APP_PROFILE`` env > default."""
    return cli_profile or env_profile or DEFAULT_PROFILE


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Return a new dict with ``override`` recursively merged over ``base``."""
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(value, Mapping) and isinstance(existing, dict):
            merged[key] = deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def load_yaml_file(path: Path, *, required: bool = False) -> dict[str, Any]:
    """Load a YAML file; missing file → {} (warning), invalid file → ConfigurationError."""
    if not path.exists():
        if required:
            raise ConfigurationError(f"Required configuration file not found: {path}")
        logger.warning("Configuration file not found, skipping", path=str(path))
        return {}
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError(f"Top level of {path} must be a mapping, got {type(data).__name__}")
    return data


def apply_env_overrides(data: dict[str, Any], overrides: Mapping[str, str]) -> None:
    """Apply ``APP__SECTION__KEY`` overrides in place (double-underscore path)."""
    for env_key, env_val in overrides.items():
        if not env_key.startswith(ENV_OVERRIDE_PREFIX):
            continue
        keys = env_key[len(ENV_OVERRIDE_PREFIX) :].lower().split("__")
        target = data
        for key in keys[:-1]:
            existing = target.get(key)
            if not isinstance(existing, dict):
                target[key] = {}
            target = target[key]
        target[keys[-1]] = env_val
        logger.debug("Applied env override", path="__".join(keys))


def apply_cli_overrides(data: dict[str, Any], overrides: Mapping[str, str]) -> None:
    """Apply CLI overrides in place (highest precedence)."""
    for key, value in overrides.items():
        if value is None:
            continue
        data[key] = value
        logger.debug("Applied CLI override", key=key)


def load_config(
    config_dir: Path,
    profile: str,
    *,
    env_overrides: Mapping[str, str] | None = None,
    cli_overrides: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Load and merge the full configuration for a profile."""
    data = load_yaml_file(config_dir / f"{DEFAULT_PROFILE}.yaml", required=True)
    if profile != DEFAULT_PROFILE:
        profile_data = load_yaml_file(config_dir / f"{profile}.yaml")
        data = deep_merge(data, profile_data)
        logger.info("Loaded profile", profile=profile)
    else:
        logger.info("Loaded profile", profile=profile)
    apply_env_overrides(data, dict(env_overrides or {}))
    apply_cli_overrides(data, dict(cli_overrides or {}))
    return data


class ProfiledConfig:
    """Dot-notation access over the merged profiled configuration."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    def get(self, key_path: str, default: Any = None) -> Any:
        """Retrieve a value with dot notation, e.g. ``get("chunking.max_file_size_mb")``."""
        value: Any = self._data
        for key in key_path.split("."):
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value

    def __getitem__(self, key_path: str) -> Any:
        sentinel = object()
        value = self.get(key_path, sentinel)
        if value is sentinel:
            raise KeyError(key_path)
        return value


def find_config_dir(explicit: str | None = None) -> Path | None:
    """Resolve the config directory.

    An **explicit** directory is authoritative: it must contain a
    ``default.yaml`` or ``None`` is returned (no silent fallback).
    Otherwise: ``CWD/config`` > repo ``config/`` > ``None``.
    """
    package_dir = Path(__file__).resolve().parent  # src/docmd
    if explicit:
        candidate = Path(explicit).expanduser().resolve()
        return candidate if (candidate / f"{DEFAULT_PROFILE}.yaml").exists() else None
    for candidate in (Path.cwd() / "config", package_dir.parent.parent / "config"):
        if (candidate / f"{DEFAULT_PROFILE}.yaml").exists():
            return candidate
    return None
