"""Reverse-search temp uploads must be user-scoped — the key IS the deletion handle.

These objects used to be written as `reverse-search/{timestamp}_{uuid}.jpg`, with no
user anywhere in the key or the metadata. Nothing in the database referenced them, so
account deletion provably could not find them, and the privacy policy draft was about
to publish that as a permanent admission. Keying them by user made the deletion claim
true instead.

The sweep that consumes this prefix is tested in test_account_deletion_s3.py; what is
pinned here is the write side, so the two cannot drift apart silently.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from utils.s3_uploader import S3Uploader, reverse_search_user_prefix


class _FakeClient:
    def __init__(self):
        self.put_calls = []

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)

    def generate_presigned_url(self, op, Params, ExpiresIn):  # boto3 casing
        return f"https://bucket.s3.us-east-1.amazonaws.com/{Params['Key']}?sig=x"


def _uploader() -> S3Uploader:
    """An S3Uploader with the boto3 client swapped out — __init__ is bypassed so no
    credentials, region lookup or network call is involved."""
    uploader = object.__new__(S3Uploader)
    uploader.bucket_name = "eura-test-bucket"
    uploader.region = "us-east-1"
    uploader.s3_client = _FakeClient()
    return uploader


def test_prefix_helper_needs_no_boto3():
    """`delete_account` calls this from inside its S3-failure `except` handler
    (via s3_storage.reverse_search_prefix). If computing a prefix could raise —
    which a module-level boto3 import would allow — a log line would break
    account deletion, the one thing 5.1.1(v) says must always work."""
    import utils.s3_uploader as mod

    assert "boto3" not in dir(mod), "boto3 must stay a lazy import in this leaf module"
    assert reverse_search_user_prefix("u-42") == "reverse-search/u-42/"


def test_key_is_user_scoped():
    uploader = _uploader()

    uploader.upload_image(b"jpegbytes", "u-42")

    key = uploader.s3_client.put_calls[0]["Key"]
    assert key.startswith(reverse_search_user_prefix("u-42"))
    assert key.startswith("reverse-search/u-42/")
    assert key.endswith(".jpg")


def test_user_id_also_lands_in_metadata():
    """Belt and braces: if a key layout ever changes, the metadata still identifies
    the owner well enough for a manual sweep."""
    uploader = _uploader()

    uploader.upload_image(b"jpegbytes", "u-42")

    assert uploader.s3_client.put_calls[0]["Metadata"]["user-id"] == "u-42"


def test_missing_user_id_is_refused_rather_than_written_unscoped():
    """The failure mode this guards is silent: an unscoped object writes fine, serves
    fine, and is simply unreachable forever afterwards."""
    uploader = _uploader()

    with pytest.raises(ValueError, match="user_id"):
        uploader.upload_image(b"jpegbytes", "")

    assert uploader.s3_client.put_calls == []


def test_presigned_url_round_trips_through_delete_image():
    """delete_image parses the key back out of the presigned URL. The extra path
    segment in a user-scoped key must not break that parse."""
    uploader = _uploader()
    url = uploader.upload_image(b"jpegbytes", "u-42")
    written_key = uploader.s3_client.put_calls[0]["Key"]

    deleted = []
    uploader.s3_client.delete_object = lambda Bucket, Key: deleted.append(Key)

    assert uploader.delete_image(url) is True
    assert deleted == [written_key]
