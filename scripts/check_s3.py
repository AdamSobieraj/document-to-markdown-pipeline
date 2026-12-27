"""Check the S3/MinIO connection and list the objects in a bucket.

Usage:
    uv run python scripts/check_s3.py --bucket my-bucket [--prefix docs/]

The bucket can be passed with ``--bucket`` or read from the profiled config
(``bucket`` / ``bucket_name`` key). S3 credentials come from the environment
(see ``.env.example``); they are never stored in the repo.
"""

import argparse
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Check S3/MinIO connectivity and list a bucket.")
    parser.add_argument("--bucket", default=None, help="S3 bucket to check")
    parser.add_argument("--prefix", default="", help="Optional key prefix to list")
    args = parser.parse_args()

    bucket = _resolve_bucket(args.bucket)
    if not bucket:
        logger.error("No bucket configured (use --bucket or set 'bucket' in config/)")
        return 2

    try:
        client = S3Client(get_settings().s3())
        client.head_bucket(bucket)
    except PipelineError as exc:
        logger.error("Cannot reach bucket", bucket=bucket, error=str(exc))
        return 1

    logger.info("OK — bucket reachable", bucket=bucket)

    objects = list(client.list_objects_meta(bucket, args.prefix))
    total = sum(obj.size for obj in objects)
    print("-" * 72)
    for obj in objects:
        print(f"{obj.size:>14,} B  {obj.last_modified}  {obj.key}")
    print("-" * 72)
    print(f"Total: {len(objects)} objects, {total:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
