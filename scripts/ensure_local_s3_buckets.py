"""Seed the pipeline's S3 buckets on a local S3 endpoint (Silo, via docker compose).

``docmd`` reads and writes S3 but never creates buckets itself. Bring up the
local S3 first (``sudo docker compose up -d`` → Silo on :9000), then run this
script to create the source + destination buckets the pipeline expects.

With no arguments it uses the buckets named by the active profile (same
resolution as ``bootstrap``); otherwise each argument is treated as a bucket
name. Connection settings come from the same ``S3_*`` env vars the pipeline
reads (defaults: ``http://localhost:9000``, ``minioadmin``/``minioadmin``,
``eu-north-1``).

Usage:
    uv run scripts/ensure_local_s3_buckets.py            # profile's buckets
    uv run scripts/ensure_local_s3_buckets.py mybucket   # explicit name(s)
"""

from __future__ import annotations

import os
import sys

import boto3

from docmd.bootstrap import _load_profiled_config

# Profile 'default' source + destination bucket; used only when neither the CLI
# nor the active profile provides a name, so the helper never dead-ends.
DEFAULT_BUCKETS = ("mojsuperbucket",)


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value else default


def _client_names() -> list[str]:
    cfg = _load_profiled_config(None, None)
    names: list[str] = []
    for key in ("bucket", "out-bucket"):
        value = cfg.get(key)
        if value and str(value) not in names:
            names.append(str(value))
    return names


def main(argv: list[str]) -> int:
    buckets = [str(name) for name in argv] or _client_names() or list(DEFAULT_BUCKETS)

    region = _env("S3_REGION", _env("AWS_REGION", "eu-north-1"))
    client = boto3.client(
        "s3",
        endpoint_url=_env("S3_ENDPOINT", "http://localhost:9000"),
        aws_access_key_id=_env("S3_AKID", _env("AWS_ACCESS_KEY_ID", "minioadmin")),
        aws_secret_access_key=_env("S3_SK", _env("AWS_SECRET_ACCESS_KEY", "minioadmin")),
        region_name=region,
    )

    existing = {bucket["Name"] for bucket in client.list_buckets().get("Buckets", [])}
    for name in buckets:
        if name in existing:
            print(f"{name}: already exists")
            continue
        create: dict[str, object] = {"Bucket": name}
        if region != "us-east-1":
            create["CreateBucketConfiguration"] = {"LocationConstraint": region}
        client.create_bucket(**create)
        print(f"{name}: created")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
