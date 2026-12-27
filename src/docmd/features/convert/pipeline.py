"""Conversion pipeline (feature service): Load → Parse → Save.

The :class:`MarkDownConverter` is the feature's public service. It performs
**no adapter construction itself** — loader, saver and parser selector are
injected (see :mod:`docmd.bootstrap`, the composition root).
"""

import os
from collections.abc import Sequence
from typing import Any, Literal

import structlog
from langchain_core.documents import Document

from docmd.config import PreflightSettings
from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.metadata_builder import MetadataBuilder
from docmd.features.convert.preflight import FileStructureValidator
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.schemas.file_key import FileKeyValidator, warn_unexpected_extension
from docmd.schemas.flexible_metadata import FlexibleMetadata
from docmd.schemas.processing_result import ProcessingResult

logger = structlog.get_logger(__name__)

StorageKind = Literal["s3", "local"]


class MarkDownConverter:
    """Main pipeline orchestrator for converting documents to Markdown.

    Steps: load raw data → select parser → parse to Markdown → save Markdown
    + metadata. Each step is delegated to a specialized component.

    The constructor takes fully-wired ports (constructor injection); use
    :func:`docmd.bootstrap.create_converter` to build one from configuration.
    """

    def __init__(
        self,
        *,
        source_type: StorageKind,
        destination_type: StorageKind,
        loader: BaseDataLoader,
        saver: BaseDataSaver,
        parser_selector: ParserSelector | None = None,
        metadata_builder: MetadataBuilder | None = None,
        max_file_size_mb: int = 100,
        preflight: PreflightSettings | None = None,
        allowed_extensions: Sequence[str] | None = None,
    ) -> None:
        self.source_type = source_type
        self.destination_type = destination_type
        self.loader = loader
        self.saver = saver
        self.parser_selector = parser_selector or ParserSelector()
        self.metadata_builder = metadata_builder or MetadataBuilder()
        self.max_file_size_mb = max_file_size_mb
        self.preflight = preflight or PreflightSettings()
        self.allowed_extensions = tuple(allowed_extensions or ())

        logger.info(
            "MarkDownConverter initialized",
            source_type=source_type,
            destination_type=destination_type,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_file_list(self) -> list[str]:
        """All file keys/paths available in the source."""
        return list(self.loader.list_files())

    def process_all_files(self) -> list[dict[str, Any]]:
        """Process every file in the source; returns one result dict per file.

        Raises:
            PipelineError: pre-flight validation failures (before any file
                is processed) and other domain errors.
        """
        results: list[dict[str, Any]] = []
        processed_count = 0
        error_count = 0

        logger.info("Gathering list of files from source")
        all_files = self.get_file_list()
        total_files = len(all_files)

        logger.info("Running pre-flight file structure validation")
        validator = FileStructureValidator(
            self.loader,
            max_file_size_mb=self.max_file_size_mb,
            settings=self.preflight,
        )
        validator.validate_all(all_files)
        logger.info("Pre-flight validation passed", files=total_files)

        logger.info("Starting processing pipeline", total_files=total_files)
        for idx, file_key in enumerate(all_files, 1):
            logger.info("Processing file", index=idx, total=total_files, file_key=file_key)

            try:
                result = self.process_single_file(file_key)
            except Exception as exc:  # noqa: BLE001 - per-file isolation
                logger.error("Unexpected error processing file", file_key=file_key, error=str(exc))
                result = {
                    "file_key": file_key,
                    "status": "error",
                    "error": f"Unexpected exception: {exc}",
                }

            result = self._normalize_result(file_key, result)
            results.append(result)

            if result.get("status") == "success":
                processed_count += 1
                logger.info("Successfully processed file", file_key=file_key)
            else:
                error_count += 1
                logger.warning("Failed to process file", file_key=file_key, error=result.get("error"))

        logger.info(
            "Pipeline completed",
            total=total_files,
            success=processed_count,
            errors=error_count,
        )
        return results

    def process_single_file(self, file_key: str) -> dict[str, Any]:
        """Run one file through load → parse → save; always returns a dict."""
        # Validate file key (hard checks) + extension warning (soft).
        try:
            FileKeyValidator(file_key=file_key)
        except ValueError as exc:
            logger.error("Invalid file key", file_key=file_key, error=str(exc))
            return {"file_key": file_key, "status": "error", "error": f"Invalid file key: {exc}"}
        warn_unexpected_extension(file_key, self.allowed_extensions or None)

        logger.debug("Processing file", file_key=file_key)

        # STEP 1: Load raw data.
        raw_data = self.loader.load_raw_data(file_key)
        if not raw_data:
            logger.warning("No data loaded from source", file_key=file_key)
            return {"file_key": file_key, "status": "empty", "error": "No data loaded from source"}

        # STEP 2: Select parser.
        parser = self.parser_selector.get_parser(file_key)

        # STEP 3: Parse to Markdown.
        ext = os.path.splitext(file_key)[1].lower()
        documents = parser.parse(raw_data, ext=ext)
        if not documents:
            logger.warning("No documents generated after parsing", file_key=file_key)
            return {
                "file_key": file_key,
                "status": "empty",
                "error": "No documents generated after parsing",
            }

        # STEP 4: Save Markdown and build metadata.
        metadata = self._save_and_build_metadata(file_key, documents)
        if FlexibleMetadata.validate_metadata(metadata):
            logger.debug("Metadata validation passed", file_key=file_key)

        logger.info("Successfully processed file", file_key=file_key, documents=len(documents))
        return {
            "file_key": file_key,
            "status": "success",
            "document_count": len(documents),
            "metadata": metadata,
            "documents": documents,
        }

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _save_and_build_metadata(self, file_key: str, documents: list[Document]) -> dict[str, Any]:
        """Save Markdown + metadata; returns the metadata dict (always)."""
        try:
            markdown_content = self.metadata_builder.combine_documents_to_markdown(documents)
            markdown_key = self.saver.save_markdown(file_key, markdown_content)
            markdown_url = self.saver.get_markdown_url(markdown_key)

            domain = self.loader.extract_domain(file_key)
            source_url = self.loader.build_source_uri(file_key)

            metadata = self.metadata_builder.build_file_metadata(
                file_key=file_key,
                domain=domain,
                source_url=source_url,
                storage_type=self.source_type,
                markdown_path=markdown_key,
                markdown_url=markdown_url,
            )

            metadata_key = self.saver.save_metadata(file_key, metadata)
            logger.info("Metadata saved", key=metadata_key)

            self.metadata_builder.enrich_documents(documents, metadata)
            return metadata
        except Exception as exc:  # noqa: BLE001 - keep the file result, report the failure
            logger.error("Error saving/built metadata", file_key=file_key, error=str(exc))
            return {
                "file_key": file_key,
                "error": str(exc),
                "status": "metadata_build_failed",
            }

    @staticmethod
    def _normalize_result(file_key: str, result: object) -> dict[str, Any]:
        """Ensure the per-file result is a well-formed dict (defensive parity)."""
        if not isinstance(result, dict):
            logger.error("process_single_file returned non-dict", file_key=file_key, got=type(result).__name__)
            result = {
                "file_key": file_key,
                "status": "error",
                "error": f"Processing returned invalid type: {type(result).__name__}",
            }
        out = dict(result)
        out.setdefault("file_key", file_key)
        if "status" not in out:
            out["status"] = "error"
            out["error"] = "Missing status field in result"

        # Optional structural validation (informational only — the result is
        # never rewritten, so typed values such as ``Document`` objects survive).
        try:
            ProcessingResult.model_validate(out)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Result validation warning", file_key=file_key, error=str(exc))
        return out
