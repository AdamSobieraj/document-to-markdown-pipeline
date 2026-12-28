"""Contract tests for the data loader/saver ports.

The same behavioral assertions run against every implementation: the in-memory
fake and the local-filesystem adapters. An implementation that passes this
suite is interchangeable at the port boundary.

Implementations may return *different key formats* (the local loader yields
absolute paths, the fake yields the keys it was given), so the tests derive
expected content from the returned keys rather than assuming one format.
"""

import json
from pathlib import Path

import pytest

from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from tests.fakes.fakes import FakeDataLoader, FakeDataSaver

FILES = {
    "general/a.txt": b"hello world",
    "standards/b.md": b"# hi\nbody\n",
}


def _expected_payload(key: str) -> bytes:
    norm = key.replace("\\", "/")
    for file_key, payload in FILES.items():
        if norm.endswith(file_key):
            return payload
    pytest.fail(f"no expected payload for key {key!r}")


@pytest.fixture
def local_pair(tmp_path: Path) -> tuple[BaseDataLoader, BaseDataSaver]:
    from docmd.adapters.local.loader import LocalDataLoader
    from docmd.adapters.local.saver import LocalDataSaver

    for key, payload in FILES.items():
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return LocalDataLoader(str(tmp_path)), LocalDataSaver(str(tmp_path))


@pytest.fixture
def fake_pair() -> tuple[BaseDataLoader, BaseDataSaver]:
    return FakeDataLoader(FILES), FakeDataSaver()


@pytest.fixture(params=["local_pair", "fake_pair"])
def pair(request) -> tuple[BaseDataLoader, BaseDataSaver]:
    return request.getfixturevalue(request.param)


# ---------------------------------------------------------------------------
# Loader contract
# ---------------------------------------------------------------------------


def test_implements_port(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, saver = pair
    assert isinstance(loader, BaseDataLoader)
    assert isinstance(saver, BaseDataSaver)


def test_list_files_returns_all(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    files = list(loader.list_files())
    assert len(files) == len(FILES)


def test_load_raw_data_roundtrip(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    payloads = {loader.load_raw_data(key) for key in loader.list_files()}
    assert payloads == set(FILES.values())


def test_get_file_size_matches_content(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    for key in loader.list_files():
        payload = _expected_payload(key)
        assert loader.get_file_size(key) == len(payload)


def test_load_sample_is_a_prefix(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    for key in loader.list_files():
        payload = _expected_payload(key)
        sample = loader.load_sample(key, 5)
        assert sample == payload[:5]
        assert len(sample) <= 5


def test_extract_domain_is_nonempty(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    for key in loader.list_files():
        domain = loader.extract_domain(key)
        assert isinstance(domain, str)
        assert domain.strip()


def test_build_source_uri_is_a_uri(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, _ = pair
    for key in loader.list_files():
        uri = loader.build_source_uri(key)
        assert "://" in uri


# ---------------------------------------------------------------------------
# Saver contract
# ---------------------------------------------------------------------------


def test_save_markdown_roundtrip(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, saver = pair
    key = next(loader.list_files())
    handle = saver.save_markdown(key, "converted markdown")
    assert handle

    if isinstance(saver, FakeDataSaver):
        assert saver.markdown[handle] == "converted markdown"
    else:
        path = Path(handle)
        assert path.is_file()
        assert path.read_text(encoding="utf-8") == "converted markdown"


def test_save_metadata_roundtrip(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, saver = pair
    key = next(loader.list_files())
    meta = {"source": loader.build_source_uri(key), "domain": loader.extract_domain(key)}
    handle = saver.save_metadata(key, meta)
    assert handle

    if isinstance(saver, FakeDataSaver):
        assert saver.metadata[handle] == meta
    else:
        path = Path(handle)
        assert path.is_file()
        assert json.loads(path.read_text(encoding="utf-8")) == meta


def test_get_markdown_url_is_nonempty(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    loader, saver = pair
    key = next(loader.list_files())
    handle = saver.save_markdown(key, "x")
    assert saver.get_markdown_url(handle)


def test_output_exists_requires_both(pair: tuple[BaseDataLoader, BaseDataSaver]) -> None:
    """``output_exists`` is True only when markdown AND metadata are present."""
    loader, saver = pair
    key = next(loader.list_files())
    assert saver.output_exists(key) is False
    saver.save_markdown(key, "body")
    assert saver.output_exists(key) is False  # markdown only is not "complete"
    saver.save_metadata(key, {"k": "v"})
    assert saver.output_exists(key) is True
