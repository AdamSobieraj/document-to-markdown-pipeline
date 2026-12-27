"""docmd — document-to-markdown pipeline (CLI ETL: Load → Parse → Save).

Converts PDF/DOCX/XLSX/PPTX/TXT documents to Markdown plus ``_metadata.json``,
reading from S3/MinIO or the local file system and writing to the same.

Public API:
    from docmd import MarkDownConverter
    from docmd.bootstrap import create_converter
"""

from docmd.domain.errors import (
    ConfigurationError,
    NotFoundError,
    PipelineError,
    PreFlightValidationError,
    TransientError,
    UnauthorizedError,
)
from docmd.features.convert.pipeline import MarkDownConverter
from docmd.ports.data_loader import BaseDataLoader
from docmd.ports.data_saver import BaseDataSaver
from docmd.ports.vision import VisionClient

__version__ = "0.1.0"

__all__ = [
    "BaseDataLoader",
    "BaseDataSaver",
    "ConfigurationError",
    "MarkDownConverter",
    "NotFoundError",
    "PipelineError",
    "PreFlightValidationError",
    "TransientError",
    "UnauthorizedError",
    "VisionClient",
    "__version__",
]
