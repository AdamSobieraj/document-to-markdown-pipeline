"""Tests for MetadataBuilder (file metadata + document enrichment)."""

from langchain_core.documents import Document

from docmd.features.convert.metadata_builder import MetadataBuilder


def test_build_file_metadata_core_fields() -> None:
    meta = MetadataBuilder.build_file_metadata(
        file_key="standards/iso-19075/standard.pdf",
        domain="standards",
        source_url="s3://bucket/standards/iso-19075/standard.pdf",
        storage_type="s3",
    )
    assert meta["source"] == "s3://bucket/standards/iso-19075/standard.pdf"
    assert meta["title"] == "standard.pdf"
    assert meta["extension"] == ".pdf"
    assert meta["domain"] == "standards"
    assert meta["url"] == "s3://bucket/standards/iso-19075/standard.pdf"
    # tags carry storage type and lowercased domain
    assert meta["tags"] == ["s3", "standards"]
    # unset optional fields are cleaned out (None removed)
    assert "page_number" not in meta
    assert "markdown_path" not in meta
    assert "markdown_url" not in meta


def test_build_file_metadata_adds_markdown_locations() -> None:
    meta = MetadataBuilder.build_file_metadata(
        file_key="a/b.txt",
        domain="Docs",
        source_url="file://a/b.txt",
        storage_type="local",
        markdown_path="out/b.md",
        markdown_url="s3://out/b.md",
    )
    assert meta["markdown_path"] == "out/b.md"
    assert meta["markdown_url"] == "s3://out/b.md"
    assert meta["tags"] == ["local", "docs"]


def test_enrich_documents_merges_metadata() -> None:
    base = {"domain": "standards", "source": "s3://bkt/x.pdf"}
    docs = [
        Document(page_content="one", metadata={"page_number": 1}),
        Document(page_content="two", metadata={"page_number": 2, "domain": "override"}),
    ]
    out = MetadataBuilder.enrich_documents(docs, base)
    assert out[0].metadata["domain"] == "standards"
    assert out[0].metadata["page_number"] == 1
    # document-specific values win over base
    assert out[1].metadata["domain"] == "override"
    assert out[1].metadata["source"] == "s3://bkt/x.pdf"


def test_enrich_documents_does_not_mutate_base() -> None:
    base = {"domain": "standards"}
    MetadataBuilder.enrich_documents([Document(page_content="x", metadata={"page_number": 1})], base)
    assert base == {"domain": "standards"}  # base dict itself untouched


def test_combine_documents_to_markdown_separates_pages() -> None:
    docs = [
        Document(page_content="page one", metadata={"page_number": 1}),
        Document(page_content="page two", metadata={"page_number": 2}),
    ]
    md = MetadataBuilder.combine_documents_to_markdown(docs)
    assert md == ("<!-- Page 1 -->\n\npage one\n\n---\n\n<!-- Page 2 -->\n\npage two")


def test_combine_documents_without_page_numbers() -> None:
    docs = [Document(page_content="a"), Document(page_content="b")]
    assert MetadataBuilder.combine_documents_to_markdown(docs) == "a\n\n---\n\nb"
