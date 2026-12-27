"""Tests for the dataclass metadata models (pure data)."""

import dataclasses

from docmd.domain.metadata import BaseMetadata, ChunkMetadata, FileMetadata


def test_file_metadata_defaults() -> None:
    m = FileMetadata(source="file://docs/a.pdf")
    assert m.domain == "general"
    assert m.tags == []
    assert m.page_number is None


def test_metadata_fields_are_independent_per_instance() -> None:
    a = FileMetadata(source="s1")
    b = FileMetadata(source="s2")
    a.tags.append("x")
    assert b.tags == []  # default_factory, not a shared list


def test_to_dict_keeps_set_values() -> None:
    m = FileMetadata(
        source="s3://bkt/doc.pdf",
        title="Tytuł",
        domain="standards",
        tags=["iso"],
        page_number=4,
    )
    d = m.to_dict()
    assert d["source"] == "s3://bkt/doc.pdf"
    assert d["title"] == "Tytuł"
    assert d["domain"] == "standards"
    assert d["tags"] == ["iso"]
    assert d["page_number"] == 4


def test_to_dict_removes_none_values() -> None:
    d = FileMetadata(source="file://x").to_dict()
    assert "title" not in d
    assert "url" not in d
    assert "page_number" not in d
    # non-None fields stay, even falsy ones
    assert d["tags"] == []
    assert d["domain"] == "general"


def test_chunk_metadata_to_payload_flattens_extras() -> None:
    cm = ChunkMetadata(source="file://x", extra_data={"custom": 42})
    p = cm.to_payload()
    assert p["custom"] == 42
    assert "extra_data" not in p


def test_chunk_metadata_schema_has_priority_over_extras() -> None:
    cm = ChunkMetadata(source="file://win", extra_data={"source": "extra-lose"})
    p = cm.to_payload()
    assert p["source"] == "file://win"


def test_chunk_metadata_payload_removes_none_fields() -> None:
    cm = ChunkMetadata(source="file://x", url=None)
    p = cm.to_payload()
    assert "url" not in p


def test_base_metadata_line_fields_exist() -> None:
    names = {f.name for f in dataclasses.fields(BaseMetadata)}
    assert {"source", "title", "domain", "tags"} <= names
    assert "document_line_start" in names
    assert "document_line_end" in names
