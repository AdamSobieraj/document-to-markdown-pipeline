"""Upload a local directory tree to an S3/MinIO bucket.

Usage:
    uv run python scripts/upload_to_s3.py --bucket my-bucket --dir ./inputs
    uv run python scripts/upload_to_s3.py --dir ./inputs --create-bucket --prefix docs/

Relative structure under ``--dir`` is preserved as the object key. Hidden files
(dotfiles) are skipped. S3 credentials come from the environment (``.env``).
"""

import argparse
import os
import sys

import structlog

from docmd.adapters.s3.client import S3Client
from docmd.config import get_settings
from docmd.config_loader import find_config_dir, load_config, resolve_profile
from docmd.domain.errors import PipelineError

logger = structlog.get_logger(__name__)


def _resolve_bucket(cli_bucket: str | None) -> str | None:
    """CLI flag wins, then the profiled config, else ``None``."""
    settings = get_settings()
    if cli_bucket:
        return cli_bucket
    config_dir = find_config_dir(None)
    if config_dir is None:
        return None
    profile = resolve_profile(None, settings.app_profile)
    cfg = load_config(config_dir, profile, env_overrides=settings.app_overrides)
    value = cfg.get("bucket") or cfg.get("bucket_name")
    if isinstance(value, str) and value:
        return value
    return None


def _ensure_bucket(client: S3Client, bucket: str, create: bool) -> None:
    try:
        client.head_bucket(bucket)
    except PipelineError:
        if not create:
            raise
        logger.info("Bucket missing — creating", bucket=bucket)
        client.create_bucket(bucket)


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload a local directory tree to S3/MinIO.")
    parser.add_argument("--bucket", default=None, help="Target S3 bucket")
    parser.add_argument("--dir", required=True, help="Local directory to upload")
    parser.add_argument("--prefix", default="", help="Optional key prefix in the bucket")
    parser.add_argument("--create-bucket", action="store_true", help="Create the bucket if it is missing")
    args = parser.parse_args()

    bucket = _resolve_bucket(args.bucket)
    if not bucket:
        logger.error("No bucket configured (use --bucket or set 'bucket' in config/)")
        return 2

    root = os.path.abspath(args.dir)
    if not os.path.isdir(root):
        logger.error("Source directory does not exist", dir=args.dir)
        return 2

    try:
        client = S3Client(get_settings().s3())
        _ensure_bucket(client, bucket, args.create_bucket)
    except PipelineError as exc:
        logger.error("Cannot prepare bucket", bucket=bucket, error=str(exc))
        return 1

    prefix = args.prefix.strip("/")
    uploaded = 0
    logger.info("Uploading", source=root, bucket=bucket)
    for dirpath, _dirs, filenames in os.walk(root):
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full_path = os.path.join(dirpath, name)
            rel = os.path.relpath(full_path, root).replace(os.sep, "/")
            key = f"{prefix}/{rel}" if prefix else rel
            with open(full_path, "rb") as handle:
                client.upload_bytes(bucket, key, handle.read())
            uploaded += 1

    logger.info("Upload complete", files=uploaded, bucket=bucket)
    print(f"Uploaded {uploaded} files to s3://{bucket}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
