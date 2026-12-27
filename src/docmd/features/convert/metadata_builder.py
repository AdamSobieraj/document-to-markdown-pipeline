"""Metadata building for converted files (pure logic, no I/O)."""

import os
from typing import Any

from langchain_core.documents import Document

from docmd.domain.metadata import FileMetadata


class MetadataBuilder:
    """Centralizes metadata creation for files and their documents."""

    @staticmethod
    def build_file_metadata(
        file_key: str,
        domain: str,
        source_url: str,
        storage_type: str,
        markdown_path: str | None = None,
        markdown_url: str | None = None,
    ) -> dict[str, Any]:
        """Build the full file-level metadata dict (``None`` fields cleaned out)."""
        filename = os.path.basename(file_key)
        ext = os.path.splitext(file_key)[1].lower()

        meta_obj = FileMetadata(
            source=source_url,
            title=filename,
            extension=ext,
            url=source_url,
            domain=domain,
            tags=[storage_type, domain.lower()],
            page_number=None,
        )
        metadata: dict[str, Any] = meta_obj.to_dict()

        if markdown_path:
            metadata["markdown_path"] = markdown_path
        if markdown_url:
            metadata["markdown_url"] = markdown_url
        return metadata

    @staticmethod
    def enrich_documents(
        documents: list[Document],
        base_metadata: dict[str, Any],
    ) -> list[Document]:
        """Merge file-level metadata into every document (doc fields win)."""
        for doc in documents:
            merged = base_metadata.copy()
            merged.update(doc.metadata)
            doc.metadata = merged
        return documents

    @staticmethod
    def combine_documents_to_markdown(documents: list[Document]) -> str:
        """Combine documents into a single Markdown string (pages separated by ``---``)."""
        markdown_parts: list[str] = []
        for index, doc in enumerate(documents):
            if index > 0:
                markdown_parts.append("\n\n---\n\n")
            if doc.metadata.get("page_number"):
                markdown_parts.append(f"<!-- Page {doc.metadata['page_number']} -->\n\n")
            markdown_parts.append(doc.page_content)
        return "".join(markdown_parts)
