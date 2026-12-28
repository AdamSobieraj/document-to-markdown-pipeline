"""Integration test: the CLI entry point runs end-to-end and emits a run report."""

from pathlib import Path

import pytest

from docmd.main import main


def _write(base: Path, rel: str, payload: bytes) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def test_cli_local_run_reports_and_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, "general/note.txt", b"cli integration body")

    code = main(
        [
            "--source-type",
            "local",
            "--dest-type",
            "local",
            "--dir",
            str(tmp_path),
            "--out-dir",
            str(tmp_path),
        ]
    )

    assert code == 0
    # A single machine-readable run-report line is emitted on completion.
    out = capsys.readouterr().out or ""
    assert "run_report" in out
    # Output produced end to end.
    assert (tmp_path / "general" / "note.md").is_file()
