"""Composition root: config → concrete adapters → feature services.

This is the **only** module in the codebase that imports concrete adapters.
Features receive fully-wired ports (constructor injection); tests build their
own composition with fakes. Which adapter is used is selected by configuration
(``source-type`` / ``dest-type``), never by branches inside features.
"""

from functools import lru_cache
from typing import Any

import structlog

from docmd.adapters.local.loader import LocalDataLoader
from docmd.adapters.local.saver import LocalDataSaver
from docmd.adapters.s3.client import S3Client
from docmd.adapters.s3.loader import S3DataLoader
from docmd.adapters.s3.saver import S3DataSaver
from docmd.adapters.vision.openai_compat import OpenAICompatVisionClient
from docmd.config import get_settings
from docmd.config_loader import (
    ProfiledConfig,
    find_config_dir,
    load_config,
    resolve_profile,
)
from docmd.domain.errors import ConfigurationError
from docmd.domain.parsers.base import BaseDocumentParser
from docmd.domain.parsers.pdf import PdfParser
from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver

logger = structlog.get_logger(__name__)

VALID_KINDS: tuple[str, ...] = ("s3", "local")


@lru_cache
def _get_s3_client() -> S3Client:
    """One shared S3 client per process (loader + saver reuse it)."""
    return S3Client(get_settings().s3())


def _build_pdf_parser() -> BaseDocumentParser:
    """Lazy PDF parser: built on first use, so non-PDF runs need no LLM config."""
    return PdfParser(OpenAICompatVisionClient(get_settings().llm()))


def _load_profiled_config(
    profile: str | None,
    config_dir: str | None,
) -> ProfiledConfig:
    """Resolve the profiled configuration (warn + continue when none is found)."""
    settings = get_settings()
    resolved_profile = resolve_profile(profile, settings.app_profile)
    resolved_dir = find_config_dir(config_dir)
    if resolved_dir is None:
        if config_dir is not None:
            # Explicit directory must be valid — fail fast (misconfiguration must be visible).
            raise ConfigurationError(f"Configuration directory has no default.yaml: {config_dir}")
        logger.warning(
            "No configuration directory found; relying on CLI arguments and defaults",
            profile=resolved_profile,
        )
        return ProfiledConfig({})
    data = load_config(resolved_dir, resolved_profile, env_overrides=settings.app_overrides)
    return ProfiledConfig(data)


def _first(cfg: ProfiledConfig, *keys: str) -> str | None:
    """First non-empty string among alternative config keys."""
    for key in keys:
        value = cfg.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _build_loader(
    kind: str,
    cfg: ProfiledConfig,
    *,
    bucket: str | None,
    prefix: str | None,
    directory: str | None,
) -> BaseDataLoader:
    if kind == "s3":
        bucket_name = bucket or _first(cfg, "bucket", "bucket_name")
        if not bucket_name:
            raise ConfigurationError("S3 source requires a bucket (config key 'bucket' or --bucket)")
        prefix_value = prefix or _first(cfg, "prefix") or ""
        logger.info("Source: S3", bucket=bucket_name, prefix=prefix_value)
        return S3DataLoader(bucket_name, prefix=prefix_value, s3_client=_get_s3_client())
    directory_value = directory or _first(cfg, "dir", "directory")
    if not directory_value:
        raise ConfigurationError("Local source requires a directory (config key 'dir' or --dir)")
    logger.info("Source: local", directory=directory_value)
    return LocalDataLoader(directory_value)


def _build_saver(
    kind: str,
    cfg: ProfiledConfig,
    *,
    out_bucket: str | None,
    output_directory: str | None,
    source_directory: str | None,
) -> BaseDataSaver:
    if kind == "s3":
        bucket_name = out_bucket or _first(cfg, "out-bucket", "output_bucket") or _first(cfg, "bucket", "bucket_name")
        if not bucket_name:
            raise ConfigurationError("S3 destination requires a bucket (config key 'out-bucket' or --out-bucket)")
        logger.info("Destination: S3", bucket=bucket_name)
        return S3DataSaver(bucket_name, s3_client=_get_s3_client())
    directory_value = output_directory or _first(cfg, "out-dir", "output_directory", "dir", "directory")
    if not directory_value:
        raise ConfigurationError("Local destination requires a directory (config key 'out-dir' or --out-dir)")
    logger.info("Destination: local", directory=directory_value)
    return LocalDataSaver(directory_value, source_directory=source_directory)


def create_converter(
    source_type: str | None = None,
    destination_type: str | None = None,
    *,
    profile: str | None = None,
    config_dir: str | None = None,
    bucket: str | None = None,
    prefix: str | None = None,
    out_bucket: str | None = None,
    directory: str | None = None,
    output_directory: str | None = None,
    max_file_size_mb: int | None = None,
) -> MarkDownConverter:
    """Build a fully-wired :class:`MarkDownConverter` from configuration.

    Values are resolved (low → high): defaults < profiled YAML < env
    (``APP__*``) < the explicit arguments of this function (CLI).
    """
    cfg = _load_profiled_config(profile, config_dir)

    source_kind = (source_type or str(cfg.get("source-type") or "s3")).lower()
    dest_kind = (destination_type or str(cfg.get("dest-type") or "s3")).lower()
    if source_kind not in VALID_KINDS:
        raise ConfigurationError(f"Invalid source-type: {source_kind!r} (expected one of {VALID_KINDS})")
    if dest_kind not in VALID_KINDS:
        raise ConfigurationError(f"Invalid destination-type: {dest_kind!r} (expected one of {VALID_KINDS})")

    allowed_raw: Any = cfg.get("chunking.allowed_extensions")
    allowed = tuple(str(ext).lower() for ext in (allowed_raw or ()))
    max_size = int(max_file_size_mb or cfg.get("chunking.max_file_size_mb") or 100)

    loader = _build_loader(source_kind, cfg, bucket=bucket, prefix=prefix, directory=directory)
    saver = _build_saver(
        dest_kind,
        cfg,
        out_bucket=out_bucket,
        output_directory=output_directory,
        source_directory=directory,
    )

    return MarkDownConverter(
        source_type=source_kind,  # type: ignore[arg-type]
        destination_type=dest_kind,  # type: ignore[arg-type]
        loader=loader,
        saver=saver,
        parser_selector=ParserSelector(pdf_parser_factory=_build_pdf_parser),
        max_file_size_mb=max_size,
        preflight=get_settings().preflight(),
        allowed_extensions=allowed or None,
    )
