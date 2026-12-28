"""Unit tests for the local data saver (output path mapping)."""

from pathlib import Path

from docmd.adapters.local.saver import LocalDataSaver


def test_local_to_local_mirrors_source_structure(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "general").mkdir(parents=True)
    key = str(src / "general" / "note.txt")
    saver = LocalDataSaver(str(tmp_path / "out"), source_directory=str(src))

    md_path = saver.save_markdown(key, "# note")
    saver.save_metadata(key, {"n": 1})

    assert md_path == str(tmp_path / "out" / "general" / "note.md")
    assert saver.output_exists(key)


def test_s3_to_local_preserves_key_structure(tmp_path: Path) -> None:
    """Regression: same basename from different folders used to clobber each other."""
    saver = LocalDataSaver(str(tmp_path / "out"))  # source_directory=None → S3-style keys

    a = saver.save_markdown("general/note.txt", "A")
    b = saver.save_markdown("other/note.txt", "B")

    assert a == str(tmp_path / "out" / "general" / "note.md")
    assert b == str(tmp_path / "out" / "other" / "note.md")
    with open(a, encoding="utf-8") as handle:
        assert handle.read() == "A"
    with open(b, encoding="utf-8") as handle:
        assert handle.read() == "B"


def test_s3_to_local_metadata_path_matches_markdown(tmp_path: Path) -> None:
    saver = LocalDataSaver(str(tmp_path / "out"))

    meta_path = saver.save_metadata("general/note.txt", {"key": 1})

    assert meta_path == str(tmp_path / "out" / "general" / "note_metadata.json")
