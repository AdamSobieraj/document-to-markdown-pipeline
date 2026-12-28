"""S3/MinIO client adapter (boto3).

Only this subpackage imports boto3. Vendor exceptions are translated into
domain errors at this boundary, and connection settings are injected from
:mod:`docmd.config` — nothing in this module reads ``os.environ`` directly.
"""

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import boto3
import botocore.config
import botocore.exceptions
import structlog

from docmd.config import S3Settings
from docmd.domain.errors import (
    ConfigurationError,
    NotFoundError,
    PipelineError,
    TransientError,
    UnauthorizedError,
)

logger = structlog.get_logger(__name__)

#: CA bundle candidates searched next to the repo root (local dev, Docker image).
_CA_FALLBACK_CANDIDATES = ("root-ca.pem", "root-ca.crt", "ca.pem", "ca.crt")

# Repo layout: <root>/src/docmd/adapters/s3/client.py → root is parents[4].
_REPO_ROOT = Path(__file__).resolve().parents[4]


@dataclass(frozen=True, slots=True)
class S3TextObject:
    """A decoded S3 text object with response metadata."""

    text: str
    content_length: int | None = None
    content_range: str | None = None
    etag: str | None = None


@dataclass(frozen=True, slots=True)
class S3ObjectInfo:
    """A listed object (key + size + last modified), without transferring a body."""

    key: str
    size: int
    last_modified: datetime | None = None


def _resolve_ca_path(path_value: str) -> str:
    """Expand a CA bundle path; try CWD, then the repo root, then as-is."""
    normalized = Path(os.path.expanduser(os.path.expandvars(path_value)))
    if normalized.is_absolute():
        return str(normalized)
    cwd_candidate = normalized.resolve()
    if cwd_candidate.exists():
        return str(cwd_candidate)
    repo_candidate = _REPO_ROOT / path_value
    if repo_candidate.exists():
        return str(repo_candidate)
    return str(cwd_candidate)


def _find_fallback_ca_bundle() -> str | None:
    for candidate in _CA_FALLBACK_CANDIDATES:
        path = _REPO_ROOT / candidate
        if path.exists():
            return str(path)
    return None


class S3Client:
    """Thin boto3 wrapper for the operations the pipeline needs."""

    def __init__(
        self,
        settings: S3Settings,
        *,
        allowed_extensions: tuple[str, ...] | None = None,
    ) -> None:
        # Both static keys may be absent: boto3 then resolves credentials from
        # the default chain (IAM role / IRSA in Kubernetes, env, shared files).
        # Exactly one set is a misconfiguration and fails fast.
        if bool(settings.access_key_id) != bool(settings.secret_access_key):
            raise ConfigurationError("S3 credentials must be provided together (both S3_AKID and S3_SK, or neither)")
        self._allowed_extensions = allowed_extensions

        ca_bundle = settings.ca_bundle
        if ca_bundle is True:
            fallback = _find_fallback_ca_bundle()
            if fallback is not None:
                ca_bundle = fallback
        elif isinstance(ca_bundle, str) and ca_bundle:
            ca_bundle = _resolve_ca_path(ca_bundle)

        botocore_config = botocore.config.Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        session_kwargs: dict[str, Any] = {"region_name": settings.region}
        if settings.access_key_id and settings.secret_access_key:
            session_kwargs["aws_access_key_id"] = settings.access_key_id
            session_kwargs["aws_secret_access_key"] = settings.secret_access_key
        session = boto3.Session(**session_kwargs)
        logger.info(
            "S3Client initialized",
            endpoint=settings.endpoint_url or "<aws-default>",
            verify=ca_bundle,
        )
        # ``verify`` accepts True (system trust store), False (insecure) or a
        # bundle path — exactly the semantics of ``S3Settings.ca_bundle``.
        self._client = session.client(
            "s3",
            endpoint_url=settings.endpoint_url,
            config=botocore_config,
            verify=ca_bundle,
        )

    # ------------------------------------------------------------------
    # Error translation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _translate(exc: botocore.exceptions.ClientError, operation: str) -> PipelineError:
        error_info = exc.response.get("Error", {})
        code = str(error_info.get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("404", "NoSuchKey") or status == 404:
            return NotFoundError(f"{operation}: object not found")
        if code in ("403", "AccessDenied") or status == 403:
            return UnauthorizedError(f"{operation}: access denied")
        return TransientError(f"{operation}: {code or status} — {exc}")

    def _call(self, operation: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except botocore.exceptions.NoCredentialsError as exc:
            logger.error("S3 credentials not resolved", operation=operation, error=str(exc))
            raise ConfigurationError(
                "S3 credentials could not be resolved (set S3_AKID/S3_SK, or provide an IAM role)"
            ) from exc
        except botocore.exceptions.ClientError as exc:
            logger.error("S3 call failed", operation=operation, error=str(exc))
            raise self._translate(exc, operation) from exc
        except (
            botocore.exceptions.ConnectionError,
            botocore.exceptions.ReadTimeoutError,
            OSError,
        ) as exc:
            logger.error("S3 connection failed", operation=operation, error=str(exc))
            raise TransientError(f"{operation}: {exc}") from exc

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    def list_objects(self, bucket_name: str, prefix: str = "") -> Iterator[str]:
        """Yields object keys under ``prefix`` (server-side filtered).

        ``allowed_extensions=None`` (default) → all keys are yielded;
        otherwise only keys ending with one of the extensions.
        """
        paginator = self._client.get_paginator("list_objects_v2")
        allowed = self._allowed_extensions
        try:
            for page in paginator.paginate(Bucket=bucket_name, Prefix=prefix or ""):
                for obj in page.get("Contents", []):
                    key: str = obj["Key"]
                    if key.endswith("/"):
                        continue  # zero-byte "folder" markers
                    if allowed is not None and not key.lower().endswith(tuple(allowed)):
                        continue
                    yield key
        except botocore.exceptions.NoCredentialsError as exc:
            logger.error("S3 credentials not resolved", error=str(exc))
            raise ConfigurationError(
                "S3 credentials could not be resolved (set S3_AKID/S3_SK, or provide an IAM role)"
            ) from exc
        except botocore.exceptions.ClientError as exc:
            logger.error("S3 list failed", error=str(exc))
            raise self._translate(exc, "list_objects") from exc
        except (botocore.exceptions.ConnectionError, botocore.exceptions.ReadTimeoutError) as exc:
            logger.error("S3 list connection failed", error=str(exc))
            raise TransientError(f"list_objects: {exc}") from exc

    def download_bytes(self, bucket_name: str, key: str) -> bytes:
        """Downloads the full object as bytes."""
        response = self._call(
            f"download_bytes:{key}",
            lambda: self._client.get_object(Bucket=bucket_name, Key=key),
        )
        return bytes(response["Body"].read())

    def get_file_size(self, bucket_name: str, key: str) -> int:
        """Returns the object size in bytes (HEAD request, no body transfer)."""
        response = self._call(
            f"get_file_size:{key}",
            lambda: self._client.head_object(Bucket=bucket_name, Key=key),
        )
        return int(response.get("ContentLength", 0))

    def download_bytes_range(self, bucket_name: str, key: str, start_byte: int, end_byte: int) -> bytes:
        """Downloads a byte range ``[start_byte, end_byte]`` (inclusive)."""
        range_header = f"bytes={start_byte}-{end_byte}"
        response = self._call(
            f"download_bytes_range:{key}",
            lambda: self._client.get_object(Bucket=bucket_name, Key=key, Range=range_header),
        )
        return bytes(response["Body"].read())

    def upload_bytes(
        self,
        bucket_name: str,
        key: str,
        data: bytes,
        content_type: str | None = None,
    ) -> None:
        """Uploads bytes to the given key."""
        put_kwargs: dict[str, object] = {
            "Bucket": bucket_name,
            "Key": key,
            "Body": data,
            "ContentLength": len(data),
        }
        if content_type:
            put_kwargs["ContentType"] = content_type
        self._call(f"upload_bytes:{key}", lambda: self._client.put_object(**put_kwargs))

    def key_exists(self, bucket_name: str, key: str) -> bool:
        """True when the object exists (HEAD request); False on 404/403.

        Other failures (transient, other) propagate as domain errors.
        """
        try:
            self._call(f"key_exists:{key}", lambda: self._client.head_object(Bucket=bucket_name, Key=key))
            return True
        except (NotFoundError, UnauthorizedError) as exc:
            logger.debug("S3 object absent", operation="key_exists", key=key, reason=str(exc))
            return False

    def delete_object(self, bucket_name: str, key: str) -> None:
        """Deletes an object (S3 delete is idempotent; a missing key is fine)."""
        self._call(f"delete_object:{key}", lambda: self._client.delete_object(Bucket=bucket_name, Key=key))

    def head_bucket(self, bucket_name: str) -> None:
        """Checks the bucket exists and the caller may access it."""
        self._call(f"head_bucket:{bucket_name}", lambda: self._client.head_bucket(Bucket=bucket_name))

    def create_bucket(self, bucket_name: str) -> None:
        """Creates the bucket (no region-specific placement; fine for MinIO/AWS us-east)."""
        self._call(f"create_bucket:{bucket_name}", lambda: self._client.create_bucket(Bucket=bucket_name))

    def list_objects_meta(self, bucket_name: str, prefix: str = "") -> Iterator[S3ObjectInfo]:
        """Yields ``S3ObjectInfo`` for each object under ``prefix`` (sizes included)."""
        paginator = self._client.get_paginator("list_objects_v2")
        try:
            for page in paginator.paginate(Bucket=bucket_name, Prefix=prefix or ""):
                for obj in page.get("Contents", []):
                    key: str = obj["Key"]
                    if key.endswith("/"):
                        continue
                    yield S3ObjectInfo(key=key, size=int(obj.get("Size", 0)), last_modified=obj.get("LastModified"))
        except botocore.exceptions.ClientError as exc:
            logger.error("S3 list failed", error=str(exc))
            raise self._translate(exc, "list_objects_meta") from exc
        except (botocore.exceptions.ConnectionError, botocore.exceptions.ReadTimeoutError) as exc:
            logger.error("S3 list connection failed", error=str(exc))
            raise TransientError(f"list_objects_meta: {exc}") from exc

    # ------------------------------------------------------------------
    # Text helpers (used by manual scripts)
    # ------------------------------------------------------------------

    def _decode_text(self, data: bytes, *, allow_replacement: bool = False) -> str:
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            if allow_replacement:
                return data.decode("utf-8", errors="replace")
            return data.decode("windows-1252")

    @staticmethod
    def _normalize_etag(etag: str | None) -> str | None:
        if not etag:
            return None
        return etag.strip('"')

    def download_text(self, bucket_name: str, object_key: str) -> str:
        """Downloads an object and decodes it as text."""
        data = self.download_bytes(bucket_name, object_key)
        return self._decode_text(data)

    def download_text_range(
        self,
        bucket_name: str,
        object_key: str,
        start_byte: int,
        end_byte: int | None = None,
    ) -> S3TextObject:
        """Downloads a byte range and decodes it as text."""
        if start_byte < 0:
            raise ValueError("start_byte must be zero or greater.")
        if end_byte is not None and end_byte < start_byte:
            raise ValueError("end_byte must be greater than or equal to start_byte.")
        range_header = f"bytes={start_byte}-" if end_byte is None else f"bytes={start_byte}-{end_byte}"
        response = self._call(
            f"download_text_range:{object_key}",
            lambda: self._client.get_object(Bucket=bucket_name, Key=object_key, Range=range_header),
        )
        data = response["Body"].read()
        return S3TextObject(
            text=self._decode_text(data, allow_replacement=True),
            content_length=response.get("ContentLength"),
            content_range=response.get("ContentRange"),
            etag=self._normalize_etag(response.get("ETag")),
        )
