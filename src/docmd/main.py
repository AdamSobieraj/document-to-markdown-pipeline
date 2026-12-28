"""Command-line entry point (console script ``docmd``)."""

import argparse
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime

import structlog

from docmd.bootstrap import create_converter
from docmd.domain.errors import (
    ConfigurationError,
    PipelineError,
    PipelineInterruptedError,
    PreFlightValidationError,
)
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.features.convert.run_report import build_run_report
from docmd.observability.logging import configure_logging
from docmd.shared.exit_codes import EXIT_CONFIG, EXIT_FAILED, EXIT_INTERRUPTED, resolve_exit_code
from docmd.shared.graceful_stop import StopFlag, install_signal_handlers

logger = structlog.get_logger(__name__)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docmd",
        description="Convert documents (PDF/DOCX/XLSX/PPTX/TXT) to Markdown + _metadata.json.",
    )
    parser.add_argument(
        "--source-type",
        choices=["s3", "local"],
        default=None,
        help="Source backend (default: profiled 'source-type', else s3)",
    )
    parser.add_argument(
        "--dest-type",
        "--destination-type",
        dest="dest_type",
        choices=["s3", "local"],
        default=None,
        help="Destination backend (default: profiled 'dest-type', else s3)",
    )
    parser.add_argument("--bucket", default=None, help="S3 source bucket")
    parser.add_argument("--prefix", default=None, help="S3 source key prefix")
    parser.add_argument("--out-bucket", default=None, help="S3 destination bucket")
    parser.add_argument("--dir", dest="directory", default=None, help="Local source directory")
    parser.add_argument("--out-dir", dest="output_directory", default=None, help="Local destination directory")
    parser.add_argument("--profile", default=None, help="Config profile name (default: 'default')")
    parser.add_argument(
        "--config-dir", dest="config_dir", default=None, help="Directory containing default.yaml + profiles"
    )
    parser.add_argument(
        "--max-file-size-mb",
        dest="max_file_size_mb",
        type=int,
        default=None,
        help="Maximum file size in MB for the pre-flight check",
    )
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Hard-fail (exit 1) when any file fails; default is soft (exit 0 if any progress was made)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the pipeline; returns a process exit code.

    Contract: 0 = OK (soft: any progress or no failures), 1 = failed
    (--strict, or no progress with failures), 2 = configuration error,
    3 = interrupted by a stop signal (re-run to resume via skip_existing).
    """
    args = _build_arg_parser().parse_args(argv)
    configure_logging(debug=args.debug)

    stop_flag = StopFlag()
    install_signal_handlers(stop_flag)

    started = time.monotonic()
    converter: MarkDownConverter | None = None
    try:
        converter = create_converter(
            source_type=args.source_type,
            destination_type=args.dest_type,
            profile=args.profile,
            config_dir=args.config_dir,
            bucket=args.bucket,
            prefix=args.prefix,
            out_bucket=args.out_bucket,
            directory=args.directory,
            output_directory=args.output_directory,
            max_file_size_mb=args.max_file_size_mb,
            stop_flag=stop_flag,
        )
        results = converter.process_all_files()
    except PipelineInterruptedError as exc:
        logger.warning("Interrupted (re-run to resume)", error=str(exc))
        return EXIT_INTERRUPTED
    except PreFlightValidationError as exc:
        for file_key, check, detail in exc.issues:
            logger.error("Pre-flight issue", file=file_key, check=check, detail=detail)
        logger.error("Aborted: pre-flight validation failed", issues=len(exc.issues))
        return EXIT_FAILED
    except ConfigurationError as exc:
        logger.error("Configuration error", error=str(exc))
        return EXIT_CONFIG
    except PipelineError as exc:
        logger.error("Pipeline error", error=str(exc))
        return EXIT_FAILED
    else:
        report = build_run_report(
            results,
            duration_seconds=time.monotonic() - started,
            finished_at=datetime.now(UTC).isoformat(),
        )
        # One structured, machine-readable summary line for operators / alerting.
        logger.info("run_report", **report.model_dump())
        return resolve_exit_code(success=report.success, errors=report.error, empty=report.empty, strict=args.strict)
    finally:
        # Flush the tracer so a batch exporter ships all spans before exit, even
        # on the error/interrupt paths above. No-op when tracing is not wired.
        if converter is not None:
            converter.flush()


if __name__ == "__main__":
    sys.exit(main())
