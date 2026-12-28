"""Unit tests for the graceful-stop primitive and the pipeline honoring it."""

import signal as signal_module
import threading

import pytest

from docmd.domain.errors import PipelineInterruptedError
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.shared.graceful_stop import StopFlag, install_signal_handlers
from tests.fakes.fakes import FakeDataLoader, FakeDataSaver


def _converter_with_flag(flag: StopFlag) -> MarkDownConverter:
    return MarkDownConverter(
        source_type="local",
        destination_type="local",
        loader=FakeDataLoader({"general/a.txt": b"plain a", "general/b.txt": b"plain b"}),
        saver=FakeDataSaver(),
        stop_flag=flag,
    )


def test_stop_flag_latch() -> None:
    flag = StopFlag()
    assert flag.is_stopped is False
    flag.stop()
    assert flag.is_stopped is True
    flag.stop()  # idempotent
    assert flag.is_stopped is True
    flag.reset()
    assert flag.is_stopped is False


def test_install_signal_handlers_routes_to_flag() -> None:
    if threading.current_thread() is not threading.main_thread():
        pytest.skip("signal handlers can only be installed on the main thread")

    flag = StopFlag()
    install_signal_handlers(flag)
    old_term = signal_module.getsignal(signal_module.SIGTERM)
    old_int = signal_module.getsignal(signal_module.SIGINT)
    try:
        term_handler = signal_module.getsignal(signal_module.SIGTERM)
        int_handler = signal_module.getsignal(signal_module.SIGINT)
        assert callable(term_handler)
        assert callable(int_handler)
        # Simulate the OS delivering each signal by invoking the handler directly.
        term_handler(signal_module.SIGTERM, None)
        assert flag.is_stopped is True
        flag.reset()
        int_handler(signal_module.SIGINT, None)
        assert flag.is_stopped is True
    finally:
        signal_module.signal(signal_module.SIGTERM, old_term)
        signal_module.signal(signal_module.SIGINT, old_int)


def test_install_signal_handlers_is_noop_off_main_thread() -> None:
    flag = StopFlag()
    outcome: dict[str, object] = {"ran": False, "error": None}

    def _run() -> None:
        outcome["ran"] = True
        try:
            install_signal_handlers(flag)
        except Exception as exc:  # noqa: BLE001 - capture any failure
            outcome["error"] = exc

    thread = threading.Thread(target=_run)
    thread.start()
    thread.join()
    assert outcome["ran"] is True
    assert outcome["error"] is None  # must not raise from a non-main thread
    assert flag.is_stopped is False  # flag left untouched


def test_pipeline_honors_pre_stopped_flag() -> None:
    flag = StopFlag()
    flag.stop()
    conv = _converter_with_flag(flag)
    with pytest.raises(PipelineInterruptedError):
        conv.process_all_files()


def test_pipeline_runs_to_completion_when_not_stopped() -> None:
    conv = _converter_with_flag(StopFlag())
    results = conv.process_all_files()
    assert len(results) == 2
    assert all(r["status"] == "success" for r in results)
