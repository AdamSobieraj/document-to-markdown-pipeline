"""Unit tests for S3Client credential handling (boto3 default-chain support)."""

import pytest

from docmd.adapters.s3.client import S3Client
from docmd.config import S3Settings
from docmd.domain.errors import ConfigurationError


def test_missing_credentials_are_allowed_for_the_default_chain() -> None:
    """No static keys → boto3's default chain (IAM role / IRSA) may supply them."""
    client = S3Client(S3Settings())
    assert client is not None


def test_both_credentials_still_work() -> None:
    client = S3Client(S3Settings(access_key_id="akid", secret_access_key="sk"))
    assert client is not None


@pytest.mark.parametrize(
    "settings",
    [
        S3Settings(access_key_id="akid"),
        S3Settings(secret_access_key="sk"),
    ],
    ids=["access_key_only", "secret_key_only"],
)
def test_single_credential_is_a_configuration_error(settings: S3Settings) -> None:
    with pytest.raises(ConfigurationError):
        S3Client(settings)


def _no_credentials(**_kwargs: object) -> None:
    import botocore.exceptions

    raise botocore.exceptions.NoCredentialsError(message="unable to locate credentials")


class _Pager:
    """A paginator whose ``paginate`` raises, as boto3 would without credentials."""

    def paginate(self, **_kwargs: object) -> None:
        _no_credentials()


class _NoCredsBotocoreClient:
    """Stand-in for the botocore S3 client whose chain resolves to no credentials."""

    def get_object(self, **kwargs: object) -> None:
        _no_credentials(**kwargs)

    def head_object(self, **kwargs: object) -> None:
        _no_credentials(**kwargs)

    def get_paginator(self, _name: str) -> _Pager:
        return _Pager()


def test_unresolvable_credentials_in_a_call_are_a_configuration_error() -> None:
    """When the chain truly resolves to nothing, surface a clean ConfigurationError."""
    client = S3Client(S3Settings())
    client._client = _NoCredsBotocoreClient()  # type: ignore[assignment]
    with pytest.raises(ConfigurationError):
        client.download_bytes("bucket", "a.pdf")


def test_unresolvable_credentials_in_listing_are_a_configuration_error() -> None:
    client = S3Client(S3Settings())
    client._client = _NoCredsBotocoreClient()  # type: ignore[assignment]
    with pytest.raises(ConfigurationError):
        list(client.list_objects("bucket"))
