"""Environment configuration.

This module is the **only** place in the codebase that reads ``os.environ``
(via pydantic-settings, including the local ``.env`` file). Everything else
receives its values through constructor injection, which keeps adapters and
domain logic testable.

Profiled (non-secret) configuration lives in the YAML files under ``config/``
and is loaded by :mod:`docmd.config_loader` — see that module for precedence.
"""

import json
import os
from functools import lru_cache

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

from docmd.domain.preflight_checks import (
    DEFAULT_FORMAT_CHECKS,
    parse_format_checks,
    parse_hex_bytes,
)


class S3Settings(BaseModel):
    """Resolved connection settings for an S3/MinIO backend."""

    access_key_id: str | None = None
    secret_access_key: str | None = None
    region: str = "eu-north-1"
    endpoint_url: str | None = None
    #: ``True`` (system trust store), ``False`` (insecure) or a CA bundle path.
    ca_bundle: bool | str = True


class LlmSettings(BaseModel):
    """Resolved OpenAI-compatible vision endpoint settings."""

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    default_headers: dict[str, str] = {}
    timeout_seconds: float = 600.0


class GotenbergSettings(BaseModel):
    """Resolved Gotenberg (office→PDF) endpoint settings."""

    base_url: str | None = None
    api_key: str | None = None
    timeout_seconds: float = 120.0


class PreflightSettings(BaseModel):
    """Resolved pre-flight file integrity check settings."""

    pdf_magic: bytes = b"%PDF"
    zip_local_header: bytes = b"PK\x03\x04"
    max_text_sample_bytes: int = 8192
    format_checks: dict[str, str] = {
        ".pdf": "pdf",
        ".docx": "zip",
        ".xlsx": "zip",
        ".pptx": "zip",
        ".md": "text",
        ".txt": "text",
        ".xml": "text",
        ".xsd": "text",
        ".json": "text",
    }


class Settings(BaseSettings):
    """Raw environment values: S3 credentials, LLM endpoint, pre-flight knobs.

    Environment names are matched case-insensitively by pydantic-settings
    (``s3_akid`` reads ``S3_AKID``, ``llm_base_url`` reads ``LLM_BASE_URL``, …).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- S3 / MinIO ---
    s3_akid: str | None = None
    s3_sk: str | None = None
    s3_region: str | None = None
    aws_region: str | None = None
    s3_endpoint: str | None = None
    s3_ssl_verify: str | None = None
    aws_ssl_verify: str | None = None
    s3_ca_bundle: str | None = None
    aws_ca_bundle: str | None = None

    # --- LLM (OpenAI-compatible endpoint) ---
    llm_base_url: str | None = None
    chat_base_url: str | None = None
    llm_model: str | None = None
    chat_model: str | None = None
    llm_api_key: str | None = None
    chat_api_key: str | None = None
    openai_api_key: str | None = None
    default_headers: str | None = None

    # --- Gotenberg (office → PDF; used only when conversion is enabled) ---
    gotenberg_base_url: str | None = None
    gotenberg_api_key: str | None = None
    gotenberg_timeout: float | None = None

    # --- Pre-flight checks ---
    pdf_magic: str | None = None
    zip_local_header: str | None = None
    max_text_sample_bytes: int | None = None
    format_checks: str | None = None

    # --- Misc ---
    app_profile: str | None = None
    valid_file_extensions: str | None = None

    @property
    def app_overrides(self) -> dict[str, str]:
        """All ``APP__SECTION__KEY`` env vars, consumed by the config loader.

        The ``APP__`` prefix is kept: ``apply_env_overrides`` only honours keys
        that start with it and strips it itself before merging.
        """
        prefix = "APP__"
        return {key: value for key, value in os.environ.items() if key.startswith(prefix)}

    def valid_extensions(self) -> tuple[str, ...]:
        """Parsed ``VALID_FILE_EXTENSIONS`` (comma separated, lowercased)."""
        raw = self.valid_file_extensions or ""
        return tuple(ext.strip().lower() for ext in raw.split(",") if ext.strip())

    def s3(self) -> S3Settings:
        """Resolve S3 connection settings from the raw env values."""
        verify_flag = (self.s3_ssl_verify or self.aws_ssl_verify or "").strip().lower()
        bundle = self.s3_ca_bundle or self.aws_ca_bundle
        if verify_flag in {"0", "false", "no", "off"}:
            ca_bundle: bool | str = False
        elif bundle:
            ca_bundle = os.path.expandvars(os.path.expanduser(bundle))
        else:
            ca_bundle = True
        return S3Settings(
            access_key_id=self.s3_akid,
            secret_access_key=self.s3_sk,
            region=self.s3_region or self.aws_region or "eu-north-1",
            endpoint_url=self.s3_endpoint,
            ca_bundle=ca_bundle,
        )

    def llm(self) -> LlmSettings:
        """Resolve the vision endpoint settings (first non-empty source wins)."""
        headers: dict[str, str] = {}
        if self.default_headers:
            try:
                parsed = json.loads(self.default_headers)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                headers = {str(key): str(value) for key, value in parsed.items()}
        return LlmSettings(
            base_url=self.llm_base_url or self.chat_base_url,
            model=self.llm_model or self.chat_model,
            api_key=self.llm_api_key or self.chat_api_key or self.openai_api_key,
            default_headers=headers,
        )

    def gotenberg(self) -> GotenbergSettings:
        """Resolve the Gotenberg (office→PDF) endpoint settings."""
        return GotenbergSettings(
            base_url=self.gotenberg_base_url,
            api_key=self.gotenberg_api_key,
            timeout_seconds=float(self.gotenberg_timeout or 120.0),
        )

    def preflight(self) -> PreflightSettings:
        """Resolve pre-flight check settings with sensible defaults."""
        pdf_magic = self.pdf_magic or "%PDF"
        zip_header = self.zip_local_header or "504b0304"
        return PreflightSettings(
            pdf_magic=pdf_magic.encode("ascii", errors="replace"),
            zip_local_header=parse_hex_bytes(zip_header),
            max_text_sample_bytes=int(self.max_text_sample_bytes or 8192),
            format_checks=parse_format_checks(self.format_checks or DEFAULT_FORMAT_CHECKS),
        )


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance (clear the cache in tests after changing env)."""
    return Settings()
