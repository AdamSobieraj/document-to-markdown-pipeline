"""Composition root: config → concrete adapters → feature services.

This is the **only** module in the codebase that imports concrete adapters.
Features receive fully-wired ports (constructor injection); tests build their
own composition with fakes. Which adapter is used is selected by configuration
(``source-type`` / ``dest-type``), never by branches inside features.
"""

from functools import lru_cache
from typing import Any

import structlog

from docmd.adapters.errors.structlog_reporter import StructlogErrorReporter
from docmd.adapters.http.gotenberg import GotenbergConverter
from docmd.adapters.local.loader import LocalDataLoader
from docmd.adapters.local.saver import LocalDataSaver
from docmd.adapters.local.source_store import LocalSourceArtifactStore
from docmd.adapters.s3.client import S3Client
from docmd.adapters.s3.loader import S3DataLoader
from docmd.adapters.s3.saver import S3DataSaver
from docmd.adapters.s3.source_store import S3SourceArtifactStore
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
from docmd.ports.converter import OfficeToPdfConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.ports.source_store import SourceArtifactStore
from docmd.ports.tracing import Tracer
from docmd.shared.graceful_stop import StopFlag
from docmd.shared.retry import RetrySettings

logger = structlog.get_logger(__name__)

VALID_KINDS: tuple[str, ...] = ("s3", "local")


@lru_cache
def _get_s3_client() -> S3Client:
    """One shared S3 client per process (loader + saver reuse it)."""
    return S3Client(get_settings().s3())


def _build_pdf_parser(retry: RetrySettings) -> BaseDocumentParser:
    """Lazy PDF parser: built on first use, so non-PDF runs need no LLM config."""
    return PdfParser(OpenAICompatVisionClient(get_settings().llm(), retry=retry))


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
    allowed_extensions: tuple[str, ...] | None = None,
) -> BaseDataLoader:
    if kind == "s3":
        bucket_name = bucket or _first(cfg, "bucket", "bucket_name")
        if not bucket_name:
            raise ConfigurationError("S3 source requires a bucket (config key 'bucket' or --bucket)")
        prefix_value = prefix or _first(cfg, "prefix") or ""
        logger.info("Source: S3", bucket=bucket_name, prefix=prefix_value)
        return S3DataLoader(
            bucket_name,
            prefix=prefix_value,
            s3_client=_get_s3_client(),
            allowed_extensions=allowed_extensions,
        )
    directory_value = directory or _first(cfg, "dir", "directory")
    if not directory_value:
        raise ConfigurationError("Local source requires a directory (config key 'dir' or --dir)")
    logger.info("Source: local", directory=directory_value)
    return LocalDataLoader(directory_value, allowed_extensions=allowed_extensions)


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
        s3_settings = get_settings().s3()
        return S3DataSaver(
            bucket_name,
            s3_client=_get_s3_client(),
            endpoint_url=s3_settings.endpoint_url,
            region=s3_settings.region,
        )
    directory_value = output_directory or _first(cfg, "out-dir", "output_directory", "dir", "directory")
    if not directory_value:
        raise ConfigurationError("Local destination requires a directory (config key 'out-dir' or --out-dir)")
    logger.info("Destination: local", directory=directory_value)
    return LocalDataSaver(directory_value, source_directory=source_directory)


def _truthy(value: object, *, default: bool) -> bool:
    """Interpret a config toggle that may be a bool, number, or string."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _build_retry_settings(cfg: ProfiledConfig) -> RetrySettings:
    """Read the resilience tuning (``retry.*``) from the profiled config.

    Defaults match :class:`RetrySettings`. ``max_attempts: 1`` disables
    retries (single attempt).
    """
    return RetrySettings(
        max_attempts=int(cfg.get("retry.max_attempts", 3) or 3),
        base_delay_seconds=float(cfg.get("retry.base_delay_seconds", 0.5) or 0.5),
        max_delay_seconds=float(cfg.get("retry.max_delay_seconds", 15.0) or 15.0),
        jitter=_truthy(cfg.get("retry.jitter"), default=True),
    )


def _build_tracer(cfg: ProfiledConfig) -> Tracer | None:
    """Build the tracing backend (``observability.tracing.*``) when enabled.

    Returns ``None`` when tracing is off (the default) — the pipeline then
    emits no-op spans, keeping the base image lean (no OpenTelemetry required).
    The OpenTelemetry adapter is imported lazily, so the optional extra is only
    needed when tracing is actually turned on.
    """
    enabled = _truthy(cfg.get("observability.tracing.enabled"), default=False)
    if not enabled:
        return None

    service_name = str(cfg.get("observability.tracing.service_name") or "docmd")
    endpoint_raw = cfg.get("observability.tracing.endpoint")
    endpoint = endpoint_raw.strip() if isinstance(endpoint_raw, str) and endpoint_raw.strip() else None
    sample_ratio = float(cfg.get("observability.tracing.sample_ratio", 1.0) or 1.0)

    if not endpoint:
        logger.warning("Tracing enabled but no OTLP endpoint configured; tracing disabled")
        return None

    try:
        from docmd.adapters.observability.otel_tracer import OtelTracer
    except ImportError as exc:
        raise ConfigurationError(
            "Tracing is enabled but OpenTelemetry is not installed. "
            "Install the extra with: uv sync --extra observability "
            "(or: pip install 'docmd[observability]')."
        ) from exc

    logger.info(
        "Tracing enabled",
        service_name=service_name,
        endpoint=endpoint,
        sample_ratio=sample_ratio,
    )
    return OtelTracer(service_name, endpoint=endpoint, sample_ratio=sample_ratio)


def _build_office_conversion(
    cfg: ProfiledConfig,
    *,
    source_kind: str,
    bucket: str | None,
    retry: RetrySettings,
) -> tuple[OfficeToPdfConverter | None, SourceArtifactStore | None, frozenset[str] | None]:
    """Build the office→PDF step (converter + source store) when enabled.

    Returns ``(None, None, None)`` when conversion is off or the Gotenberg
    endpoint is not configured, so the pipeline falls back to the legacy
    office parsers (backward compatible).
    """
    enabled = _truthy(cfg.get("conversion.office_to_pdf"), default=True)
    if not enabled:
        logger.info("Office→PDF conversion disabled by config; using legacy office parsers")
        return None, None, None

    settings = get_settings().gotenberg()
    if not settings.base_url:
        logger.warning(
            "Office→PDF enabled but GOTENBERG_BASE_URL is not set; using legacy office parsers",
        )
        return None, None, None

    extensions_raw: Any = cfg.get("conversion.office_extensions")
    extensions = frozenset(str(ext).lower() for ext in (extensions_raw or ())) or None

    converter = GotenbergConverter(settings, retry=retry)
    if source_kind == "s3":
        bucket_name = bucket or _first(cfg, "bucket", "bucket_name")
        if not bucket_name:
            raise ConfigurationError("Office→PDF (S3 source) requires a bucket (config key 'bucket' or --bucket)")
        store: SourceArtifactStore = S3SourceArtifactStore(bucket_name, s3_client=_get_s3_client())
    else:
        store = LocalSourceArtifactStore()

    logger.info("Office→PDF conversion enabled", base_url=settings.base_url)
    return converter, store, extensions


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
    stop_flag: StopFlag | None = None,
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
    retry = _build_retry_settings(cfg)

    loader = _build_loader(
        source_kind,
        cfg,
        bucket=bucket,
        prefix=prefix,
        directory=directory,
        allowed_extensions=allowed or None,
    )
    saver = _build_saver(
        dest_kind,
        cfg,
        out_bucket=out_bucket,
        output_directory=output_directory,
        source_directory=directory,
    )
    office_converter, source_artifact_store, office_extensions = _build_office_conversion(
        cfg,
        source_kind=source_kind,
        bucket=bucket,
        retry=retry,
    )

    skip_existing = _truthy(cfg.get("pipeline.skip_existing"), default=False)
    cleanup_converted_pdf = _truthy(cfg.get("pipeline.cleanup_converted_pdf"), default=False)
    # Bounded parallelism (1 = sequential). Guarded so a non-positive or
    # misconfigured value degrades to the safe sequential default instead of
    # failing at runtime.
    concurrency = max(1, int(cfg.get("pipeline.concurrency", 1) or 1))
    tracer = _build_tracer(cfg)

    return MarkDownConverter(
        source_type=source_kind,  # type: ignore[arg-type]
        destination_type=dest_kind,  # type: ignore[arg-type]
        loader=loader,
        saver=saver,
        parser_selector=ParserSelector(pdf_parser_factory=lambda: _build_pdf_parser(retry)),
        max_file_size_mb=max_size,
        preflight=get_settings().preflight(),
        allowed_extensions=allowed or None,
        office_converter=office_converter,
        source_store=source_artifact_store,
        office_extensions=office_extensions,
        stop_flag=stop_flag,
        skip_existing=skip_existing,
        cleanup_converted_pdf=cleanup_converted_pdf,
        error_reporter=StructlogErrorReporter(),
        concurrency=concurrency,
        tracer=tracer,
    )
