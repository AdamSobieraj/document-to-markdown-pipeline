"""Converter (pipeline) configuration validator."""

from typing import Any, Literal, Self

from pydantic import BaseModel, model_validator

from docmd.schemas.local_config import LocalConfig
from docmd.schemas.s3_config import S3Config


class ConverterConfig(BaseModel):
    """Validation model for the ``MarkDownConverter`` constructor arguments."""

    source_type: Literal["s3", "local"]
    destination_type: Literal["s3", "local"]
    config: dict[str, Any]

    @model_validator(mode="after")
    def validate_config_params(self) -> Self:
        """Ensure required parameters exist for each source/destination type."""
        if self.source_type == "s3":
            if "bucket_name" not in self.config:
                raise ValueError("S3 source requires 'bucket_name' parameter")

            s3_config = S3Config(
                bucket_name=str(self.config["bucket_name"]),
                prefix=str(self.config.get("prefix", "")),
                output_bucket=self.config.get("output_bucket"),
            )
            self.config["bucket_name"] = s3_config.bucket_name
            self.config["prefix"] = s3_config.prefix
            if s3_config.output_bucket:
                self.config["output_bucket"] = s3_config.output_bucket

        elif self.source_type == "local":
            if "directory" not in self.config:
                raise ValueError("Local source requires 'directory' parameter")

            local_config = LocalConfig(
                directory=str(self.config["directory"]),
                output_directory=self.config.get("output_directory"),
            )
            self.config["directory"] = local_config.directory
            if local_config.output_directory:
                self.config["output_directory"] = local_config.output_directory

        if self.destination_type != self.source_type:
            if (
                self.destination_type == "s3"
                and "output_bucket" not in self.config
                and "bucket_name" not in self.config
            ):
                raise ValueError("S3 destination requires 'bucket_name' or 'output_bucket' parameter")
            if (
                self.destination_type == "local"
                and "output_directory" not in self.config
                and "directory" not in self.config
            ):
                raise ValueError("Local destination requires 'directory' or 'output_directory' parameter")

        return self
