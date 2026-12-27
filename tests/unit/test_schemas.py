"""Tests for the pydantic schemas (contracts + validation rules)."""

import pytest
from pydantic import ValidationError

from docmd.schemas.converter_config import ConverterConfig
from docmd.schemas.file_key import FileKeyValidator
from docmd.schemas.file_metadata import FileMetadata
from docmd.schemas.flexible_metadata import FlexibleMetadata
from docmd.schemas.local_config import LocalConfig
from docmd.schemas.processing_result import ProcessingResult
from docmd.schemas.s3_config import S3Config

# ---------------------------------------------------------------------------
# S3 / Local / Converter config
# ---------------------------------------------------------------------------


def test_s3_config_valid_bucket() -> None:
    cfg = S3Config(bucket_name="my-bucket", prefix="p/")
    assert cfg.bucket_name == "my-bucket"
    assert cfg.prefix == "p/"


def test_s3_config_lowercases_and_validates_bucket() -> None:
    assert S3Config(bucket_name="My_Bucket".replace("_", "-")).bucket_name == "my-bucket"
    with pytest.raises(ValidationError):
        S3Config(bucket_name="ab")  # too short
    with pytest.raises(ValidationError):
        S3Config(bucket_name="bad_bucket")  # underscore
    with pytest.raises(ValidationError):
        S3Config(bucket_name="bkt", prefix="/bad")  # leading slash


def test_local_config_requires_directory() -> None:
    assert LocalConfig(directory="/tmp").directory == "/tmp"
    with pytest.raises(ValidationError):
        LocalConfig(directory="")


def test_converter_config_s3_source_requires_bucket() -> None:
    ConverterConfig(source_type="s3", destination_type="s3", config={"bucket_name": "bkt"})
    with pytest.raises(ValidationError):
        ConverterConfig(source_type="s3", destination_type="s3", config={})


def test_converter_config_local_source_requires_directory() -> None:
    ConverterConfig(source_type="local", destination_type="local", config={"directory": "/tmp"})
    with pytest.raises(ValidationError):
        ConverterConfig(source_type="local", destination_type="local", config={})


def test_converter_config_cross_storage() -> None:
    cfg = ConverterConfig(
        source_type="s3",
        destination_type="local",
        config={"bucket_name": "bkt", "directory": "/tmp"},
    )
    assert cfg.destination_type == "local"


def test_converter_config_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        ConverterConfig(source_type="carrier-pigeon", destination_type="local", config={"directory": "/tmp"})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# File key validation
# ---------------------------------------------------------------------------


def test_file_key_validator_accepts_valid_keys() -> None:
    for key in ("a/b/c.pdf", "standards/iso/x.pdf", "file.txt"):
        FileKeyValidator(file_key=key)


def test_file_key_validator_rejects_invalid_keys() -> None:
    with pytest.raises(ValidationError):
        FileKeyValidator(file_key="")
    with pytest.raises(ValidationError):
        FileKeyValidator(file_key="bad\\path")
    with pytest.raises(ValidationError):
        FileKeyValidator(file_key="bad\x00key")


class _RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def _add(self, level: str, **kwargs: object) -> None:
        self.records.append((level, kwargs))

    def warning(self, *a: object, **k: object) -> None:
        self._add("warning", **k)

    def error(self, *a: object, **k: object) -> None:
        self._add("error", **k)

    def info(self, *a: object, **k: object) -> None:
        self._add("info", **k)

    def debug(self, *a: object, **k: object) -> None:
        self._add("debug", **k)


def test_warn_unexpected_extension(monkeypatch) -> None:
    import docmd.schemas.file_key as fk

    rec = _RecordingLogger()
    monkeypatch.setattr(fk, "logger", rec)

    def warned() -> bool:
        return any(level == "warning" for level, _ in rec.records)

    rec.records.clear()
    fk.warn_unexpected_extension("a/b.exe", allowed_extensions=(".pdf", ".txt"))
    assert warned(), "unlisted extension should warn"

    rec.records.clear()
    fk.warn_unexpected_extension("a/b.pdf", allowed_extensions=(".pdf", ".txt"))
    assert not warned(), "listed extension should not warn"

    rec.records.clear()
    fk.warn_unexpected_extension("a/b.exe", allowed_extensions=None)
    assert not warned(), "no allow-list means no warning"

    rec.records.clear()
    fk.warn_unexpected_extension("a/b.PDF", allowed_extensions=(".pdf",))
    assert not warned(), "extension match is case-insensitive"


# ---------------------------------------------------------------------------
# File metadata schema
# ---------------------------------------------------------------------------


def test_file_metadata_is_flexible_and_optional() -> None:
    m = FileMetadata()  # all fields optional
    assert m.source is None
    assert m.storage_type is None


def test_file_metadata_storage_type_constrained() -> None:
    assert FileMetadata(source="s://x", storage_type="s3").storage_type == "s3"
    assert FileMetadata(source="s://x", storage_type="local").storage_type == "local"
    with pytest.raises(ValidationError):
        FileMetadata(source="s://x", storage_type="ftp")  # type: ignore[arg-type]


def test_file_metadata_allows_extra_fields() -> None:
    m = FileMetadata(source="s://x", custom_field="ok")
    assert m.model_extra is not None
    assert m.model_extra["custom_field"] == "ok"


# ---------------------------------------------------------------------------
# Flexible metadata validator
# ---------------------------------------------------------------------------


def test_validate_metadata_accepts_non_empty_dict() -> None:
    assert FlexibleMetadata.validate_metadata({"a": 1}) is True
    assert FlexibleMetadata.validate_metadata({"a": 0, "b": ""}) is True


def test_validate_metadata_rejects_non_dict_and_empty() -> None:
    assert FlexibleMetadata.validate_metadata("string") is False  # type: ignore[arg-type]
    assert FlexibleMetadata.validate_metadata(None) is False  # type: ignore[arg-type]
    assert FlexibleMetadata.validate_metadata({}) is False


# ---------------------------------------------------------------------------
# Processing result invariants
# ---------------------------------------------------------------------------


def _doc(content: str = "c") -> object:
    from langchain_core.documents import Document

    return Document(page_content=content, metadata={})


def test_processing_result_success_requires_documents_and_metadata() -> None:
    ProcessingResult(
        file_key="a/b.pdf",
        status="success",
        document_count=2,
        metadata={"source": "s3://x"},
        documents=[_doc(), _doc()],
    )
    with pytest.raises(ValidationError):
        ProcessingResult(file_key="a/b.pdf", status="success", document_count=0, metadata={"source": "x"}, documents=[])
    with pytest.raises(ValidationError):
        ProcessingResult(file_key="a/b.pdf", status="success", document_count=1, documents=[_doc()])


def test_processing_result_error_requires_message() -> None:
    ProcessingResult(file_key="a", status="error", error="boom")
    with pytest.raises(ValidationError):
        ProcessingResult(file_key="a", status="error")


def test_processing_result_empty_is_minimal() -> None:
    r = ProcessingResult(file_key="a", status="empty")
    assert r.status == "empty"
