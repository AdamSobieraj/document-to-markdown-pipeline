"""Unit tests for concurrent (bounded thread-pool) pipeline processing.

Covers the ``pipeline.concurrency`` setting:
- the default (``concurrency=1``) keeps the original sequential behavior;
- ``concurrency>1`` overlaps files, but never more than the configured bound;
- per-file failure isolation is preserved under concurrency;
- a stop signal (pre-set) aborts the run;
- results are always returned in stable input order.

No ``sleep``-based waiting is used: overlap is forced deterministically with a
``threading.Barrier`` (see :class:`_ConcurrencyProbe`).
"""

import threading
from typing import Any

import pytest

from docmd.domain.errors import PipelineInterruptedError
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.shared.graceful_stop import StopFlag
from tests.fakes.fakes import FakeDataLoader, FakeDataSaver


def _files(n: int) -> dict[str, bytes]:
    return {f"general/f{i:02d}.txt": f"content {i}".encode() for i in range(n)}


def _converter(*, concurrency: int, n_files: int = 4) -> MarkDownConverter:
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader(_files(n_files)),
        saver=FakeDataSaver(),
        concurrency=concurrency,
    )


def test_default_concurrency_is_sequential_and_preserves_order() -> None:
    conv = _converter(concurrency=1, n_files=4)
    assert conv.concurrency == 1
    results = conv.process_all_files()
    assert [r["file_key"] for r in results] == sorted(_files(4))
    assert all(r["status"] == "success" for r in results)


def test_concurrent_run_processes_all_files_in_stable_order() -> None:
    conv = _converter(concurrency=3, n_files=6)
    results = conv.process_all_files()
    assert [r["file_key"] for r in results] == sorted(_files(6))
    assert all(r["status"] == "success" for r in results)


def test_concurrent_run_isolates_per_file_failures() -> None:
    class _SelectiveSaver(FakeDataSaver):
        def save_markdown(self, file_key: str, content: str) -> str:
            if "boom" in file_key:
                raise RuntimeError("selective save failure")
            return super().save_markdown(file_key, content)

    loader = FakeDataLoader({"general/ok1.txt": b"a", "general/boom.txt": b"b", "general/ok2.txt": b"c"})
    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=loader,
        saver=_SelectiveSaver(),
        concurrency=3,
    )
    results = conv.process_all_files()
    by_key = {r["file_key"]: r for r in results}
    assert by_key["general/boom.txt"]["status"] == "error"
    assert by_key["general/ok1.txt"]["status"] == "success"
    assert by_key["general/ok2.txt"]["status"] == "success"
    # Order is stable (input order) even though one file failed mid-run.
    assert [r["file_key"] for r in results] == ["general/boom.txt", "general/ok1.txt", "general/ok2.txt"]


def test_concurrent_run_honors_a_pre_stopped_flag() -> None:
    flag = StopFlag()
    flag.stop()
    conv = MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader(_files(4)),
        saver=FakeDataSaver(),
        concurrency=3,
        stop_flag=flag,
    )
    with pytest.raises(PipelineInterruptedError):
        conv.process_all_files()


class _ConcurrencyProbe(MarkDownConverter):
    """Records the peak number of in-flight files to prove real overlap.

    ``process_single_file`` is replaced by a body that increments a thread-safe
    in-flight counter, then blocks on a :class:`threading.Barrier` until the
    configured number of files are in flight simultaneously. This makes the
    overlap deterministic without any ``sleep``-based waiting.
    """

    def __init__(
        self,
        *,
        barrier: threading.Barrier,
        loader: FakeDataLoader,
        saver: FakeDataSaver,
        concurrency: int,
    ) -> None:
        super().__init__(
            source_type="local",
            destination_type="local",
            loader=loader,
            saver=saver,
            concurrency=concurrency,
        )
        self._barrier = barrier
        self.inflight = 0
        self.max_inflight = 0
        self._lock = threading.Lock()

    def process_single_file(self, file_key: str) -> dict[str, Any]:
        with self._lock:
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            # Hold the slot until `barrier` files are in flight together, so the
            # measured peak reflects genuine parallelism (not serialization).
            self._barrier.wait(timeout=3)
        finally:
            with self._lock:
                self.inflight -= 1
        return {"file_key": file_key, "status": "success"}


def test_concurrent_run_actually_overlaps_within_the_bound() -> None:
    concurrency = 2
    n_files = 4
    # min(concurrency, files): with 4 files and a bound of 2, two windows of 2
    # will each pass the barrier, forcing two files to be in flight at once.
    barrier = threading.Barrier(concurrency)
    conv = _ConcurrencyProbe(
        barrier=barrier,
        loader=FakeDataLoader(_files(n_files)),
        saver=FakeDataSaver(),
        concurrency=concurrency,
    )
    conv.process_all_files()
    assert conv.max_inflight >= 2, "expected at least two files to run simultaneously"
    assert conv.max_inflight <= concurrency, "in-flight count must never exceed the configured bound"
