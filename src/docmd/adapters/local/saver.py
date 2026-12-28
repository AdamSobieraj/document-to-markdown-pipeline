"""Local filesystem data saver adapter (implements the ``BaseDataSaver`` port)."""

import json
import os
from typing import Any

import structlog

from docmd.ports.data_saver import BaseDataSaver

logger = structlog.get_logger(__name__)


class LocalDataSaver(BaseDataSaver):
    """Saves markdown + metadata into an explicit output directory.

    When ``source_directory`` is known, the folder structure under it is
    mirrored into the output directory (``general/note.txt`` →
    ``<out>/general/note.md``). When it is not (e.g. an S3→local run, where
    the source key already carries the folder structure), the key's path is
    preserved under the output directory — so same-named files from different
    folders do not clobber each other.
    """

    def __init__(self, output_directory: str, *, source_directory: str | None = None) -> None:
        self.output_directory = os.path.abspath(output_directory)
        self.source_directory = os.path.abspath(source_directory) if source_directory else None

    def save_markdown(self, source_key: str, markdown_content: str) -> str:
        """Saves markdown to ``<out>/<name>.md``; returns the written path."""
        markdown_path = self._build_markdown_path(source_key)
        os.makedirs(os.path.dirname(markdown_path), exist_ok=True)
        with open(markdown_path, "w", encoding="utf-8") as handle:
            handle.write(markdown_content)
        logger.info("Saved markdown to", path=markdown_path)
        return markdown_path

    def save_metadata(self, source_key: str, metadata: dict[str, Any]) -> str:
        """Saves metadata as ``<name>_metadata.json`` next to the markdown file."""
        metadata_path = self._build_metadata_path(source_key)
        os.makedirs(os.path.dirname(metadata_path), exist_ok=True)
        with open(metadata_path, "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2, ensure_ascii=False)
        logger.info("Saved metadata to", path=metadata_path)
        return metadata_path

    def get_markdown_url(self, markdown_path: str) -> str:
        """Generates a ``file://`` URL for the markdown file."""
        return f"file://{markdown_path}"

    def output_exists(self, source_key: str) -> bool:
        """True when both the markdown and the metadata files already exist."""
        return os.path.exists(self._build_markdown_path(source_key)) and os.path.exists(
            self._build_metadata_path(source_key)
        )

    def _relative_name(self, source_key: str) -> str:
        """Path of ``source_key`` relative to the source dir.

        When no source directory is known, the key's own folder structure is
        preserved (S3-style keys like ``general/note.txt`` become
        ``general/note.txt`` under the output dir, regardless of OS separator).
        """
        if self.source_directory:
            abs_key = os.path.abspath(source_key)
            if abs_key == self.source_directory or abs_key.startswith(self.source_directory + os.sep):
                return os.path.relpath(abs_key, self.source_directory)
        normalized = source_key.replace("\\", "/").lstrip("/")
        return normalized.replace("/", os.sep)

    def _stem(self, source_key: str) -> str:
        """Relative name with the extension removed (e.g. ``general/note``)."""
        return os.path.splitext(self._relative_name(source_key))[0]

    def _build_markdown_path(self, source_key: str) -> str:
        return os.path.join(self.output_directory, f"{self._stem(source_key)}.md")

    def _build_metadata_path(self, source_key: str) -> str:
        return os.path.join(self.output_directory, f"{self._stem(source_key)}_metadata.json")
