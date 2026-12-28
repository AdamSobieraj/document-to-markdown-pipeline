"""Conversion pipeline (feature service): Load → Parse → Save.

The :class:`MarkDownConverter` is the feature's public service. It performs
**no adapter construction itself** — loader, saver and parser selector are
injected (see :mod:`docmd.bootstrap`, the composition root).
"""

import os
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any, Literal

import structlog
from langchain_core.documents import Document

from docmd.config import PreflightSettings
from docmd.domain.errors import PipelineInterruptedError
from docmd.domain.office_conversion import OFFICE_TO_PDF_EXTENSIONS, is_converted_artifact, is_office_to_pdf
from docmd.domain.parsers.selector import ParserSelector
from docmd.features.convert.metadata_builder import MetadataBuilder
from docmd.features.convert.preflight import FileStructureValidator
from docmd.ports.converter import OfficeToPdfConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.ports.errors import ErrorReporter
from docmd.ports.source_store import SourceArtifactStore
from docmd.ports.tracing import Span, Tracer
from docmd.schemas.file_key import FileKeyValidator, warn_unexpected_extension
from docmd.schemas.processing_result import ProcessingResult
from docmd.shared.graceful_stop import StopFlag
from docmd.shared.tracing import NoopSpan

logger = structlog.get_logger(__name__)

StorageKind = Literal["s3", "local"]


class MarkDownConverter:
    """Main pipeline orchestrator for converting documents to Markdown.

    Steps: load raw data → (optionally) convert office files (docx/odt) to PDF
    via an external converter → select parser → parse to Markdown → save
    Markdown + metadata. Each step is delegated to a specialized component.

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
        office_converter: OfficeToPdfConverter | None = None,
        source_store: SourceArtifactStore | None = None,
        office_extensions: frozenset[str] | None = None,
        stop_flag: StopFlag | None = None,
        skip_existing: bool = False,
        cleanup_converted_pdf: bool = False,
        error_reporter: ErrorReporter | None = None,
        concurrency: int = 1,
        tracer: Tracer | None = None,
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
        self.office_converter = office_converter
        self.source_store = source_store
        self.office_extensions = office_extensions or OFFICE_TO_PDF_EXTENSIONS
        self.stop_flag = stop_flag
        self.skip_existing = skip_existing
        self.cleanup_converted_pdf = cleanup_converted_pdf
        self.error_reporter = error_reporter
        # Bounded parallelism. 1 = strictly sequential (the historical default);
        # >1 = up to this many files in flight on a thread pool.
        self.concurrency = max(1, concurrency)
        # Optional tracing backend; span call-sites no-op (NoopSpan) when this is None.
        self.tracer = tracer

        logger.info(
            "MarkDownConverter initialized",
            source_type=source_type,
            destination_type=destination_type,
            concurrency=self.concurrency,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_file_list(self) -> list[str]:
        """All file keys/paths available in the source.

        Generated ``pdfconvert_*`` artifacts are excluded when office→PDF
        conversion is active, so a re-run never re-processes its own output.
        """
        files = list(self.loader.list_files())
        if self.office_converter is not None:
            files = [key for key in files if not is_converted_artifact(key)]
        return files

    def process_all_files(self) -> list[dict[str, Any]]:
        """Process every file in the source; returns one result dict per file.

        With ``concurrency == 1`` (the default) files are processed strictly in
        order. With ``concurrency > 1`` they are processed on a bounded thread
        pool — at most ``concurrency`` in flight at once — while the returned
        results are still in stable input order. One file's failure never
        aborts the run.

        Raises:
            PreFlightValidationError: pre-flight validation failures (before any
                file is processed).
            PipelineInterruptedError: a stop signal (e.g. SIGTERM) was received;
                the run is safe to re-run (completed outputs are kept).
        """
        run_span = self._span("docmd.run")
        try:
            logger.info("Gathering list of files from source")
            all_files = self.get_file_list()
            total_files = len(all_files)
            run_span.set_attribute("docmd.total_files", total_files)

            logger.info("Running pre-flight file structure validation")
            validator = FileStructureValidator(
                self.loader,
                max_file_size_mb=self.max_file_size_mb,
                settings=self.preflight,
            )
            validator.validate_all(all_files)
            logger.info("Pre-flight validation passed", files=total_files)

            logger.info("Starting processing pipeline", total_files=total_files, concurrency=self.concurrency)
            if total_files and self.concurrency > 1:
                results = self._process_concurrent(all_files, run_span)
            else:
                results = self._process_sequential(all_files, run_span)

            success = sum(1 for result in results if result.get("status") == "success")
            skipped = sum(1 for result in results if result.get("status") == "skipped")
            errors = len(results) - success - skipped
            logger.info(
                "Pipeline completed",
                total=total_files,
                success=success,
                errors=errors,
                skipped=skipped,
            )
            run_span.set_attribute("docmd.success", success)
            run_span.set_attribute("docmd.errors", errors)
            run_span.set_attribute("docmd.skipped", skipped)
            if errors:
                run_span.set_status(False, f"{errors} file(s) failed")
            else:
                run_span.set_status(True)
            return results
        except Exception as exc:  # noqa: BLE001 - record the failure on the run span, then re-raise
            run_span.record_exception(exc)
            run_span.set_status(False, str(exc))
            raise
        finally:
            run_span.end()

    def flush(self) -> None:
        """Flush and release the tracer backend.

        Safe to call unconditionally — a no-op when tracing is not wired. Called
        once at the end of the run so a batch exporter ships all spans before the
        process exits.
        """
        if self.tracer is None:
            return
        try:
            self.tracer.shutdown()
        except Exception:  # noqa: BLE001 - runs in a finally block; must never break the exit
            logger.warning("Failed to shut down the tracer")

    def _process_sequential(self, all_files: Sequence[str], run_span: Span) -> list[dict[str, Any]]:
        """Process files one at a time, in order (the historical default)."""
        results: list[dict[str, Any]] = []
        total = len(all_files)
        for idx, file_key in enumerate(all_files, 1):
            if self._stop_requested():
                logger.warning(
                    "Stop requested; interrupting pipeline",
                    index=idx,
                    total=total,
                    file_key=file_key,
                )
                raise PipelineInterruptedError(f"Interrupted before processing file {idx}/{total} ({file_key})")

            logger.info("Processing file", index=idx, total=total, file_key=file_key)
            results.append(self._handle_file(file_key, run_span))
        return results

    def _process_concurrent(self, all_files: Sequence[str], run_span: Span) -> list[dict[str, Any]]:
        """Process files on a bounded thread pool, returning results in input order.

        A sliding window keeps at most ``concurrency`` files in flight. A stop
        signal stops any further submissions; already-in-flight files finish
        (bounded, never a hard kill) before the run aborts. One file's failure
        never breaks the pool or its siblings.
        """
        total = len(all_files)
        window = max(1, min(self.concurrency, total))
        collected: dict[int, dict[str, Any]] = {}

        with ThreadPoolExecutor(max_workers=window, thread_name_prefix="docmd") as pool:
            next_idx = 0
            pending: dict[Future[dict[str, Any]], int] = {}
            while next_idx < total or pending:
                if self._stop_requested():
                    completed = len(collected)
                    logger.warning(
                        "Stop requested; interrupting pipeline",
                        total=total,
                        completed=completed,
                    )
                    raise PipelineInterruptedError(f"Interrupted after {completed}/{total} files")

                while next_idx < total and len(pending) < window:
                    file_key = all_files[next_idx]
                    pending[pool.submit(self._handle_file, file_key, run_span)] = next_idx
                    next_idx += 1

                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    collected[pending.pop(future)] = future.result()

        return [collected[i] for i in range(total)]

    def _handle_file(self, file_key: str, run_span: Span) -> dict[str, Any]:
        """Process one file with isolation, emitting a ``docmd.file`` span under ``run_span``.

        A per-file failure never raises out — it becomes an ``error`` result, so
        one bad file can never abort the run (or, under concurrency, its siblings).
        """
        file_span = self._span("docmd.file", parent=run_span)
        file_span.set_attribute("docmd.file_key", file_key)
        try:
            raised: Exception | None = None
            try:
                result = self.process_single_file(file_key)
            except Exception as exc:  # noqa: BLE001 - per-file isolation
                logger.error("Unexpected error processing file", file_key=file_key, error=str(exc))
                raised = exc
                result = {
                    "file_key": file_key,
                    "status": "error",
                    "error": f"Unexpected exception: {exc}",
                }

            result = self._normalize_result(file_key, result)
            status = result.get("status")
            if status == "success":
                logger.info("Successfully processed file", file_key=file_key)
                file_span.set_status(True)
            elif status == "skipped":
                file_span.set_status(True)
            else:
                error_message = str(result.get("error") or "file processing failed")
                logger.warning("Failed to process file", file_key=file_key, error=result.get("error"))
                if status == "error":
                    self._report_file_error(file_key, result.get("error"))
                file_span.set_status(False, error_message)
                if raised is not None:
                    file_span.record_exception(raised)
                elif status == "error":
                    file_span.record_exception(RuntimeError(error_message))

            file_span.set_attribute("docmd.status", str(status))
            return result
        finally:
            file_span.end()

    def process_single_file(self, file_key: str) -> dict[str, Any]:
        """Run one file through load → parse → save; always returns a dict."""
        # Validate file key (hard checks) + extension warning (soft).
        try:
            FileKeyValidator(file_key=file_key)
        except ValueError as exc:
            logger.error("Invalid file key", file_key=file_key, error=str(exc))
            return {"file_key": file_key, "status": "error", "error": f"Invalid file key: {exc}"}
        warn_unexpected_extension(file_key, self.allowed_extensions or None)

        # Idempotency: skip when a complete output for this input already exists.
        if self.skip_existing:
            effective_key = self._effective_save_key(file_key)
            if self.saver.output_exists(effective_key):
                logger.info("Skipped: output already exists", file_key=file_key, output_for=effective_key)
                return {"file_key": file_key, "status": "skipped"}

        logger.debug("Processing file", file_key=file_key)

        # STEP 1: Load raw data.
        raw_data = self.loader.load_raw_data(file_key)
        if not raw_data:
            logger.warning("No data loaded from source", file_key=file_key)
            return {"file_key": file_key, "status": "empty", "error": "No data loaded from source"}

        # STEP 1.5: Office (docx/odt) → PDF via the external converter, stored
        # back into the source location, then follow the standard PDF path.
        original_key = file_key
        office_converted = False
        if self.office_converter is not None and is_office_to_pdf(file_key, self.office_extensions):
            try:
                pdf_bytes = self.office_converter.convert_to_pdf(raw_data, filename=os.path.basename(file_key))
            except Exception as exc:  # noqa: BLE001 - per-file isolation
                logger.error("Office→PDF conversion failed", file_key=file_key, error=str(exc))
                return {
                    "file_key": file_key,
                    "status": "error",
                    "error": f"Office→PDF conversion failed: {exc}",
                }
            if self.source_store is None:
                logger.error("Source store missing for office conversion", file_key=file_key)
                return {
                    "file_key": file_key,
                    "status": "error",
                    "error": "Source store not configured for office→PDF conversion",
                }
            converted_key = self.source_store.save_converted_pdf(file_key, pdf_bytes)
            logger.info("Converted office file to PDF", source=file_key, converted=converted_key)
            file_key = converted_key
            raw_data = pdf_bytes
            office_converted = True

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

        # STEP 4: Save Markdown and build metadata. A failure here is a real
        # error for this file, not a success with a hidden failure dict.
        try:
            metadata = self._save_and_build_metadata(file_key, documents)
        except Exception as exc:  # noqa: BLE001 - per-file isolation
            logger.error("Failed to save markdown/metadata", file_key=file_key, error=str(exc))
            return {
                "file_key": file_key,
                "status": "error",
                "error": f"Failed to save markdown/metadata: {exc}",
            }

        # STEP 5 (optional): remove the generated pdfconvert_ artifact.
        if office_converted and self.cleanup_converted_pdf and self.source_store is not None:
            try:
                self.source_store.delete_converted_pdf(original_key)
                logger.info("Cleaned up converted PDF", original=original_key)
            except Exception as exc:  # noqa: BLE001 - cleanup is best-effort
                logger.warning("Failed to clean up converted PDF", original=original_key, error=str(exc))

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

    def _span(self, name: str, *, parent: Span | None = None) -> Span:
        """Start a span, falling back to a no-op when tracing is not wired in."""
        if self.tracer is None:
            return NoopSpan()
        return self.tracer.start_span(name, parent=parent)

    def _stop_requested(self) -> bool:
        """True once a stop signal has been received (if a flag is wired)."""
        return self.stop_flag is not None and self.stop_flag.is_stopped

    def _report_file_error(self, file_key: str, error: str | None) -> None:
        """Report a failed file to the error reporter (if one is wired). Never raises.

        Defense-in-depth on top of the port's "never raises" contract: even a
        rogue reporter implementation must not be able to break the run.
        """
        if self.error_reporter is None:
            return
        try:
            self.error_reporter.report_error(
                "File processing failed",
                context={"file_key": file_key, "error": error},
            )
        except Exception:  # noqa: BLE001 - reporting must never break the pipeline
            logger.warning("Error reporter failed to deliver", file_key=file_key)

    def _effective_save_key(self, file_key: str) -> str:
        """The input key whose markdown output would be written for ``file_key``.

        For office files routed to the converter this is the derived
        ``pdfconvert_`` key (what STEP 1.5 would save), so the skip-if-exists
        check keys on the same target as the real write.
        """
        if (
            self.office_converter is not None
            and self.source_store is not None
            and is_office_to_pdf(file_key, self.office_extensions)
        ):
            return self.source_store.converted_key_for(file_key)
        return file_key

    def _save_and_build_metadata(self, file_key: str, documents: list[Document]) -> dict[str, Any]:
        """Save Markdown + metadata; returns the metadata dict.

        Raises on any failure — the caller reports the file as an error. The
        previous "swallow and return a failure dict" behavior made a failed save
        look like a successful one.
        """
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
