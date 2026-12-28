"""Unit tests for the S3 data loader's extension filtering (fake client)."""

from collections.abc import Iterator

from docmd.adapters.s3.loader import S3DataLoader


class _StubClient:
    """Just enough of ``S3Client`` for :class:`S3DataLoader` to run against."""

    def __init__(self, keys: list[str]) -> None:
        self._keys = keys

    def list_objects(self, bucket_name: str, prefix: str = "") -> Iterator[str]:
        return (key for key in self._keys if key.startswith(prefix))

    def download_bytes(self, bucket_name: str, key: str) -> bytes:
        return b"stub"


def test_loader_filters_by_allowed_extensions() -> None:
    client = _StubClient(["a/report.pdf", "a/notes.txt", "b/data.json"])
    loader = S3DataLoader("bucket", prefix="a/", s3_client=client, allowed_extensions=(".pdf",))  # type: ignore[arg-type]

    assert list(loader.list_files()) == ["a/report.pdf"]


def test_loader_keeps_everything_without_an_allowlist() -> None:
    client = _StubClient(["a/report.pdf", "a/notes.txt"])
    loader = S3DataLoader("bucket", s3_client=client)  # type: ignore[arg-type]

    assert list(loader.list_files()) == ["a/report.pdf", "a/notes.txt"]


def test_loader_filter_is_case_insensitive() -> None:
    client = _StubClient(["a/Report.PDF", "a/notes.txt"])
    loader = S3DataLoader("bucket", s3_client=client, allowed_extensions=(".pdf",))  # type: ignore[arg-type]

    assert list(loader.list_files()) == ["a/Report.PDF"]
