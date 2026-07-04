"""Tests for services/storage/s3_storage.py — the persistent closet-crop uploader.

These run WITHOUT boto3 installed: the module imports boto3 lazily, and the tests inject a
fake uploader, so the S3 network path is never exercised. What's under test is the contract
closet_db.add_item depends on (signature, key layout, durable-URL shape) and input validation.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.storage import s3_storage


class _FakeClient:
    def __init__(self):
        self.calls = []

    def put_object(self, **kwargs):
        self.calls.append(kwargs)


class _FakeUploader:
    def __init__(self, bucket="eura-closet", region="us-east-1"):
        self.bucket_name = bucket
        self.region = region
        self.s3_client = _FakeClient()


def test_module_imports_without_boto3():
    """Reaching this line means `import services.storage.s3_storage` succeeded with boto3
    absent — i.e. the boto3 import really is lazy, not module-level."""
    assert hasattr(s3_storage, "upload_image")


def test_upload_image_key_url_and_put_args(monkeypatch):
    fake = _FakeUploader(bucket="eura-closet", region="us-east-1")
    monkeypatch.setattr(s3_storage, "_get_uploader", lambda: fake)

    url = s3_storage.upload_image(b"\xff\xd8jpegbytes", "user-1", "item-9", "original")

    assert url == "https://eura-closet.s3.us-east-1.amazonaws.com/closet/user-1/item-9/original.jpg"
    assert len(fake.s3_client.calls) == 1
    call = fake.s3_client.calls[0]
    assert call["Bucket"] == "eura-closet"
    assert call["Key"] == "closet/user-1/item-9/original.jpg"
    assert call["Body"] == b"\xff\xd8jpegbytes"
    assert call["ContentType"] == "image/jpeg"
    assert call["Metadata"]["item-id"] == "item-9"


def test_display_variant_key(monkeypatch):
    fake = _FakeUploader()
    monkeypatch.setattr(s3_storage, "_get_uploader", lambda: fake)
    url = s3_storage.upload_image(b"x", "u", "i", "display")
    assert url.endswith("/closet/u/i/display.jpg")
    assert fake.s3_client.calls[0]["Key"] == "closet/u/i/display.jpg"


def test_region_is_reflected_in_url(monkeypatch):
    fake = _FakeUploader(bucket="b", region="eu-west-2")
    monkeypatch.setattr(s3_storage, "_get_uploader", lambda: fake)
    url = s3_storage.upload_image(b"x", "u", "i")
    assert url == "https://b.s3.eu-west-2.amazonaws.com/closet/u/i/original.jpg"


def test_empty_bytes_rejected_before_s3(monkeypatch):
    # No _get_uploader monkeypatch: validation must fire before any S3/boto3 access.
    with pytest.raises(ValueError, match="empty image_bytes"):
        s3_storage.upload_image(b"", "u", "i", "original")


def test_bad_variant_rejected_before_s3():
    with pytest.raises(ValueError, match="variant must be one of"):
        s3_storage.upload_image(b"x", "u", "i", "thumbnail")


def test_resolve_bucket_prefers_s3_bucket_name(monkeypatch):
    monkeypatch.setenv("S3_BUCKET_NAME", "primary")
    monkeypatch.setenv("AWS_S3_BUCKET", "fallback")
    assert s3_storage._resolve_bucket() == "primary"


def test_resolve_bucket_falls_back_to_aws_s3_bucket(monkeypatch):
    monkeypatch.delenv("S3_BUCKET_NAME", raising=False)
    monkeypatch.setenv("AWS_S3_BUCKET", "fallback")
    assert s3_storage._resolve_bucket() == "fallback"


def test_resolve_bucket_unset_raises(monkeypatch):
    monkeypatch.delenv("S3_BUCKET_NAME", raising=False)
    monkeypatch.delenv("AWS_S3_BUCKET", raising=False)
    with pytest.raises(ValueError, match="not configured"):
        s3_storage._resolve_bucket()
