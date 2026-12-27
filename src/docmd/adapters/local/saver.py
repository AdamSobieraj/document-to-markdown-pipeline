"""Local filesystem data saver adapter (implements the ``BaseDataSaver`` port)."""

import json
import os
from typing import Any

import structlog

from docmd.ports.data_saver import BaseDataSaver

logger = structlog.get_logger(__name__)


class LocalDataSaver(BaseDataSaver):
    """Saves markdown files to the local file system.

    Output is written to ``<base_directory>_markdown/`` mirroring the
    source folder structure.
    """

    def __init__(self, base_directory: str) -> None:
        self.base_directory = os.path.abspath(base_directory)
        self.markdown_directory = f"{self.base_directory}_markdown"

    def save_markdown(self, source_path: str, markdown_content: str) -> str:
        """Saves markdown to ``<base>_markdown/<rel_path>.md``."""
        markdown_path = self._build_markdown_path(source_path)
        os.makedirs(os.path.dirname(markdown_path), exist_ok=True)
        with open(markdown_path, "w", encoding="utf-8") as handle:
            handle.write(markdown_content)
        logger.info("Saved markdown to", path=markdown_path)
        return markdown_path

    def save_metadata(self, source_path: str, metadata: dict[str, Any]) -> str:
        """Saves metadata as ``<name>_metadata.json`` next to the markdown file."""
        metadata_path = self._build_metadata_path(source_path)
        os.makedirs(os.path.dirname(metadata_path), exist_ok=True)
        with open(metadata_path, "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2, ensure_ascii=False)
        logger.info("Saved metadata to", path=metadata_path)
        return metadata_path

    def get_markdown_url(self, markdown_path: str) -> str:
        """Generates a ``file://`` URL for the markdown file."""
        return f"file://{markdown_path}"

    def _build_markdown_path(self, source_path: str) -> str:
        rel_path = os.path.relpath(source_path, self.base_directory)
        base_name = os.path.splitext(rel_path)[0]
        return os.path.join(self.markdown_directory, f"{base_name}.md")

    def _build_metadata_path(self, source_path: str) -> str:
        rel_path = os.path.relpath(source_path, self.base_directory)
        base_name = os.path.splitext(rel_path)[0]
        return os.path.join(self.markdown_directory, f"{base_name}_metadata.json")
