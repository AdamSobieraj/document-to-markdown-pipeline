"""Tests for the pure config_loader API (no env, no I/O beyond tmp files)."""

from pathlib import Path

import pytest

from docmd.config_loader import (
    ProfiledConfig,
    apply_cli_overrides,
    apply_env_overrides,
    deep_merge,
    find_config_dir,
    load_config,
    load_yaml_file,
    resolve_profile,
)
from docmd.domain.errors import ConfigurationError

# ---------------------------------------------------------------------------
# Profile resolution
# ---------------------------------------------------------------------------


def test_resolve_profile_cli_beats_env():
    assert resolve_profile("cli", "env") == "cli"


def test_resolve_profile_env_fallback():
    assert resolve_profile(None, "env") == "env"


def test_resolve_profile_default():
    assert resolve_profile(None, None) == "default"


# ---------------------------------------------------------------------------
# Deep merge
# ---------------------------------------------------------------------------


def test_deep_merge_recursive():
    base = {"a": {"x": 1, "y": 2}, "b": 10}
    override = {"a": {"y": 99, "z": 3}, "c": [1, 2]}
    assert deep_merge(base, override) == {"a": {"x": 1, "y": 99, "z": 3}, "b": 10, "c": [1, 2]}


def test_deep_merge_does_not_mutate_base():
    base = {"a": {"x": 1}}
    deep_merge(base, {"a": {"y": 2}})
    assert base == {"a": {"x": 1}}


def test_deep_merge_replaces_dict_with_scalar():
    assert deep_merge({"a": {"x": 1}}, {"a": 5})["a"] == 5


def test_deep_merge_empty_override_is_noop():
    assert deep_merge({"a": 1}, {}) == {"a": 1}


# ---------------------------------------------------------------------------
# YAML loading
# ---------------------------------------------------------------------------


def test_load_yaml_parses_file(tmp_path: Path) -> None:
    path = tmp_path / "c.yaml"
    path.write_text("source-type: local\ndir: in\n", encoding="utf-8")
    assert load_yaml_file(path) == {"source-type": "local", "dir": "in"}


def test_load_yaml_missing_optional_returns_empty(tmp_path: Path) -> None:
    assert load_yaml_file(tmp_path / "nope.yaml") == {}


def test_load_yaml_missing_required_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_yaml_file(tmp_path / "nope.yaml", required=True)


def test_load_yaml_empty_file_returns_empty(tmp_path: Path) -> None:
    (tmp_path / "empty.yaml").write_text("", encoding="utf-8")
    assert load_yaml_file(tmp_path / "empty.yaml") == {}


def test_load_yaml_rejects_non_mapping(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_yaml_file(tmp_path / "bad.yaml")


# ---------------------------------------------------------------------------
# Env overrides (APP__SECTION__KEY)
# ---------------------------------------------------------------------------


def test_env_override_deep_key() -> None:
    data: dict[str, object] = {}
    apply_env_overrides(data, {"APP__SECTION__KEY": "v"})
    assert data["section"]["key"] == "v"


def test_env_override_creates_missing_sections() -> None:
    data: dict[str, object] = {}
    apply_env_overrides(data, {"APP__A__B__C": "v"})
    assert data["a"]["b"]["c"] == "v"


def test_env_override_keys_are_lowercased() -> None:
    data: dict[str, object] = {}
    apply_env_overrides(data, {"APP__MySection__MyKey": "v"})
    assert data["mysection"]["mykey"] == "v"


def test_env_override_ignores_non_prefixed() -> None:
    data: dict[str, object] = {"keep": True}
    apply_env_overrides(data, {"OTHER__KEY": "v"})
    assert data == {"keep": True}


# ---------------------------------------------------------------------------
# CLI overrides (highest precedence)
# ---------------------------------------------------------------------------


def test_cli_overrides_skip_none_values() -> None:
    data: dict[str, object] = {"source-type": "s3"}
    apply_cli_overrides(data, {"bucket": None, "prefix": "x/"})
    assert data == {"source-type": "s3", "prefix": "x/"}


# ---------------------------------------------------------------------------
# ProfiledConfig (dot notation)
# ---------------------------------------------------------------------------


def test_profiled_config_dot_notation() -> None:
    cfg = ProfiledConfig({"a": {"b": {"c": 7}}})
    assert cfg.get("a.b.c") == 7
    assert cfg.get("a.b") == {"c": 7}
    assert cfg["a.b.c"] == 7


def test_profiled_config_missing_key_returns_default() -> None:
    cfg = ProfiledConfig({})
    assert cfg.get("nope") is None
    assert cfg.get("no.path", "fallback") == "fallback"


def test_profiled_config_path_through_scalar() -> None:
    cfg = ProfiledConfig({"a": 1})
    assert cfg.get("a.b", "d") == "d"


def test_profiled_config_getitem_raises() -> None:
    cfg = ProfiledConfig({})
    with pytest.raises(KeyError):
        cfg["nope"]


# ---------------------------------------------------------------------------
# Full load_config (default < profile < env < CLI)
# ---------------------------------------------------------------------------


def test_load_config_precedence_chain(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text(
        "source-type: s3\nbucket: base-bkt\nchunking:\n  max_file_size_mb: 50\n",
        encoding="utf-8",
    )
    (tmp_path / "prod.yaml").write_text("bucket: prod-bkt\n", encoding="utf-8")

    data = load_config(
        tmp_path,
        "prod",
        env_overrides={"APP__CHUNKING__MAX_FILE_SIZE_MB": "99"},
        cli_overrides={"prefix": "x/"},
    )
    assert data["source-type"] == "s3"
    assert data["bucket"] == "prod-bkt"  # profile beats default
    assert data["chunking"]["max_file_size_mb"] == "99"  # env beats profile
    assert data["prefix"] == "x/"  # CLI applied


def test_load_config_default_profile_alone(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text("a: 1\n", encoding="utf-8")
    assert load_config(tmp_path, "default") == {"a": 1}


def test_load_config_missing_default_yaml_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_config(tmp_path, "default")


# ---------------------------------------------------------------------------
# find_config_dir
# ---------------------------------------------------------------------------


def test_find_config_dir_explicit_valid(tmp_path: Path) -> None:
    (tmp_path / "default.yaml").write_text("a: 1\n", encoding="utf-8")
    assert find_config_dir(str(tmp_path)) == tmp_path.resolve()


def test_find_config_dir_explicit_invalid_is_strict(tmp_path: Path) -> None:
    # an explicit directory that lacks default.yaml must NOT fall through
    assert find_config_dir(str(tmp_path / "missing")) is None
