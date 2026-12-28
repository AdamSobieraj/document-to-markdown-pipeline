"""Processing result validator (per-file pipeline outcome)."""

from typing import Any, Literal, Self

from langchain_core.documents import Document
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProcessingResult(BaseModel):
    """Validation model for a single file's processing result."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    file_key: str = Field(min_length=1, description="File key/path")
    status: Literal["success", "error", "empty", "skipped"] = Field(description="Processing status")
    document_count: int | None = Field(default=None, ge=0, description="Number of documents generated")
    error: str | None = Field(default=None, description="Error message if failed")
    metadata: dict[str, Any] | None = Field(default=None, description="File metadata")
    documents: list[Document] | None = Field(default=None, description="Generated documents")

    @model_validator(mode="after")
    def validate_status_fields(self) -> Self:
        """Cross-validate status with the fields it implies."""
        if self.status == "success":
            if not self.document_count:
                raise ValueError("Success status must have document_count > 0")
            if self.metadata is None:
                raise ValueError("Success status must have metadata")
        elif self.status == "error" and not self.error:
            raise ValueError("Error status must have error message")
        return self
