"""Unit tests for the S3 object URL builder (pure logic)."""

from docmd.adapters.s3.saver import build_s3_url


def test_self_hosted_endpoint_uses_path_style() -> None:
    url = build_s3_url(bucket="docs", key="general_markdown/note.md", endpoint_url="http://minio.internal:9000")
    assert url == "http://minio.internal:9000/docs/general_markdown/note.md"


def test_endpoint_trailing_slash_is_normalized() -> None:
    url = build_s3_url(bucket="docs", key="a.md", endpoint_url="http://localhost:9000/")
    assert url == "http://localhost:9000/docs/a.md"


def test_aws_region_uses_virtual_host() -> None:
    url = build_s3_url(bucket="docs", key="a.md", region="eu-north-1")
    assert url == "https://docs.s3.eu-north-1.amazonaws.com/a.md"


def test_aws_us_east_1_uses_legacy_host() -> None:
    url = build_s3_url(bucket="docs", key="a.md", region="us-east-1")
    assert url == "https://docs.s3.amazonaws.com/a.md"


def test_aws_default_region_falls_back_to_global_host() -> None:
    url = build_s3_url(bucket="docs", key="a.md")
    assert url == "https://docs.s3.amazonaws.com/a.md"
