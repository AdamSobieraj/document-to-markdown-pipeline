"""Command-line entry point (console script ``docmd``)."""

import argparse
import sys
from collections.abc import Sequence

import structlog

from docmd.bootstrap import create_converter
from docmd.domain.errors import ConfigurationError, PipelineError, PreFlightValidationError
from docmd.observability.logging import configure_logging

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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the pipeline; returns a process exit code (0 = success)."""
    args = _build_arg_parser().parse_args(argv)
    configure_logging(debug=args.debug)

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
        )
        results = converter.process_all_files()
    except PreFlightValidationError as exc:
        for file_key, check, detail in exc.issues:
            logger.error("Pre-flight issue", file=file_key, check=check, detail=detail)
        logger.error("Aborted: pre-flight validation failed", issues=len(exc.issues))
        return 1
    except ConfigurationError as exc:
        logger.error("Configuration error", error=str(exc))
        return 2
    except PipelineError as exc:
        logger.error("Pipeline error", error=str(exc))
        return 1

    total = len(results)
    success = sum(1 for r in results if r.get("status") == "success")
    errors = sum(1 for r in results if r.get("status") == "error")
    empty = sum(1 for r in results if r.get("status") == "empty")
    logger.info("Run summary", total=total, success=success, errors=errors, empty=empty)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
