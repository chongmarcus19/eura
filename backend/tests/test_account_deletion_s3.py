"""Account deletion must take the S3 crops with it — audit F6.

delete_account() used to call user_model.delete_user() and nothing else. Every
garment crop stayed in the bucket, keyed by user_id, with the row that named it
gone. 5.1.1(v) requires deletion of the account *and* its data, and migration
057:15-20 rests its indefinite-retention ruling on "account deletion purging
them like crops and embeddings" — a promise the code did not keep.

Two things are pinned here: the sweep actually targets the prefixes objects are
written under, and a failing sweep does not trap the user in their account.

The reverse-search prefix joined the sweep later, when the privacy policy draft
would otherwise have had to publish "account deletion cannot find these images".
Making the claim true beat admitting the hole.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage import s3_storage


class _FakePaginator:
    """Serves pages per prefix, the way S3 does.

    `pages` may be a plain list — which then belongs to the FIRST prefix asked
    for, since most tests here care about one — or a {prefix: pages} dict when a
    test needs both prefixes to return objects at once. An unlisted prefix yields
    nothing, so a sweep of an empty prefix is modelled rather than doubled.
    """

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def paginate(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.pages, dict):
            return iter(self.pages.get(kwargs["Prefix"], []))
        return iter(self.pages if len(self.calls) == 1 else [])


class _FakeS3Client:
    def __init__(self, pages, errors=None):
        self.paginator = _FakePaginator(pages)
        self.deleted_batches = []
        self._errors = errors or []

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self.paginator

    def delete_objects(self, Bucket, Delete):  # boto3 casing, matched deliberately
        self.deleted_batches.append(Delete["Objects"])
        return {"Errors": self._errors}


class _FakeUploader:
    def __init__(self, client):
        self.s3_client = client
        self.bucket_name = "eura-test-bucket"
        self.region = "us-east-1"


def _install(monkeypatch, pages, errors=None) -> _FakeS3Client:
    client = _FakeS3Client(pages, errors)
    monkeypatch.setattr(s3_storage, "_get_uploader", lambda: _FakeUploader(client))
    # deletion_targets reads the env directly; pin it so the test does not depend
    # on whatever the developer happens to have in backend/.env.
    monkeypatch.setenv("S3_BUCKET_NAME", "eura-test-bucket")
    monkeypatch.delenv("AWS_S3_BUCKET", raising=False)
    return client


def test_prefix_matches_where_crops_are_actually_written():
    """upload_image keys on closet/{user_id}/{item_id}/{variant}.jpg. A sweep on
    "{user_id}/" — which is what the audit suggested — would match nothing."""
    assert s3_storage.user_prefix("u-123") == "closet/u-123/"


def test_reverse_search_prefix_matches_where_temp_images_are_written():
    """The temp uploader builds `reverse-search/{user_id}/{ts}_{uuid}.jpg`. If these
    two ever disagree the sweep silently misses every temp image — and the privacy
    policy's deletion claim goes quietly false."""
    from utils.s3_uploader import reverse_search_user_prefix

    assert s3_storage.reverse_search_prefix("u-123") == "reverse-search/u-123/"
    assert reverse_search_user_prefix("u-123") == "reverse-search/u-123/"


def test_both_prefixes_are_swept(monkeypatch):
    """Closet crops AND leftover reverse-search temps. A lookup that crashes before
    its `finally` leaves a temp object behind, so the sweep cannot assume they are
    already gone."""
    client = _install(monkeypatch, [])

    s3_storage.delete_user_objects("u-7")

    assert client.paginator.calls == [
        {"Bucket": "eura-test-bucket", "Prefix": "closet/u-7/"},
        {"Bucket": "eura-test-bucket", "Prefix": "reverse-search/u-7/"},
    ]


def test_separate_temp_bucket_is_swept_too(monkeypatch):
    """S3_BUCKET_NAME and AWS_S3_BUCKET can name different buckets — closet crops go
    to the first, temp images to the second."""
    _install(monkeypatch, [])
    monkeypatch.setenv("AWS_S3_BUCKET", "eura-temp-bucket")

    assert s3_storage.deletion_targets("u-8") == [
        ("eura-test-bucket", "closet/u-8/"),
        ("eura-temp-bucket", "reverse-search/u-8/"),
    ]


def test_one_bucket_two_prefixes_is_two_targets(monkeypatch):
    """The usual deployment: both kinds of object in one bucket. That is two
    targets under disjoint prefixes — not a duplicate scan of the same ground."""
    _install(monkeypatch, [])
    monkeypatch.setenv("AWS_S3_BUCKET", "eura-test-bucket")

    assert s3_storage.deletion_targets("u-8") == [
        ("eura-test-bucket", "closet/u-8/"),
        ("eura-test-bucket", "reverse-search/u-8/"),
    ]


def test_objects_under_both_prefixes_are_counted_together(monkeypatch):
    """The count delete_account logs has to cover both sweeps. If it only ever
    reported the closet prefix, a leftover temp image would be deleted silently
    and the log would understate what was removed."""
    client = _install(
        monkeypatch,
        {
            "closet/u-5/": [{"Contents": [{"Key": f"closet/u-5/item-{i}/original.jpg"} for i in range(3)]}],
            "reverse-search/u-5/": [{"Contents": [{"Key": "reverse-search/u-5/20260826_abc12345.jpg"}]}],
        },
    )

    assert s3_storage.delete_user_objects("u-5") == 4
    assert [len(b) for b in client.deleted_batches] == [3, 1]


def test_deletes_every_page_and_reports_the_count(monkeypatch):
    pages = [
        {"Contents": [{"Key": f"closet/u-1/item-{i}/original.jpg"} for i in range(3)]},
        {"Contents": [{"Key": "closet/u-1/item-9/display.jpg"}]},
        {},  # a page with no Contents at all — must not blow up
    ]
    client = _install(monkeypatch, pages)

    assert s3_storage.delete_user_objects("u-1") == 4
    assert client.paginator.calls[0] == {"Bucket": "eura-test-bucket", "Prefix": "closet/u-1/"}
    assert [len(b) for b in client.deleted_batches] == [3, 1]


def test_batches_stay_within_the_1000_key_cap(monkeypatch):
    pages = [{"Contents": [{"Key": f"closet/u-2/item-{i}/original.jpg"} for i in range(2500)]}]
    client = _install(monkeypatch, pages)

    assert s3_storage.delete_user_objects("u-2") == 2500
    assert [len(b) for b in client.deleted_batches] == [1000, 1000, 500]


def test_partial_failure_in_the_payload_is_raised(monkeypatch):
    """delete_objects reports per-key failures in its RESPONSE, not as an
    exception — an unchecked call looks like success."""
    pages = [{"Contents": [{"Key": "closet/u-3/item-1/original.jpg"}]}]
    _install(monkeypatch, pages, errors=[{"Key": "closet/u-3/item-1/original.jpg", "Code": "AccessDenied"}])

    with pytest.raises(RuntimeError, match="AccessDenied"):
        s3_storage.delete_user_objects("u-3")


def _run_delete_account(monkeypatch, sweep):
    """Drive the real route function with the S3 sweep and DB delete stubbed."""
    from api.routes import user as user_routes

    order: list[str] = []

    def _sweep(user_id):
        order.append("s3")
        return sweep(user_id)

    def _delete_user(user_id):
        order.append("db")
        return True

    monkeypatch.setattr(user_routes.s3_storage, "delete_user_objects", _sweep)
    monkeypatch.setattr(user_routes.user_model, "delete_user", _delete_user)

    result = asyncio.run(user_routes.delete_account(current_user={"user_id": "u-9", "email": "a@b.com"}))
    return result, order


def test_s3_sweep_runs_before_the_database_cascade(monkeypatch):
    """Order is load-bearing: the rows are the only record of which keys exist,
    so sweeping after the cascade has nothing left to enumerate from."""
    result, order = _run_delete_account(monkeypatch, lambda user_id: 7)

    assert result["success"] is True
    assert order == ["s3", "db"]


def test_deletion_survives_boto3_being_unimportable(monkeypatch):
    """The bug this pins was in the FAILURE LOG, not the sweep.

    delete_account's `except` handler names both prefixes, and it reaches the
    reverse-search one through `from utils.s3_uploader import ...`. While that
    module imported boto3 at the top, an ImportError there raised INSIDE the
    handler and propagated out of delete_account — the account could not be
    deleted, which is the one thing 5.1.1(v) does not forgive. Reproduced by
    evicting the module from the import cache and poisoning boto3, so the import
    is genuinely re-attempted rather than served from cache.
    """
    import utils.s3_uploader

    monkeypatch.setitem(sys.modules, "boto3", None)
    monkeypatch.delitem(sys.modules, "utils.s3_uploader")
    monkeypatch.delitem(sys.modules, "botocore.exceptions", raising=False)

    # Prove the poison actually bites: importing boto3 now fails.
    with pytest.raises(ImportError):
        importlib.import_module("boto3")

    def _boom(user_id):
        raise ImportError("No module named 'boto3'")

    result, order = _run_delete_account(monkeypatch, _boom)

    assert result["success"] is True, "a missing boto3 must not trap the user in their account"
    assert order == ["s3", "db"]

    # And the prefix helper — the thing the log line calls — still resolved.
    assert utils.s3_uploader.reverse_search_user_prefix("u-9") == "reverse-search/u-9/"


def test_a_failed_sweep_does_not_block_deletion(monkeypatch):
    """Apple requires deletion to work. A wedged bucket must not trap the user."""

    def _boom(user_id):
        raise RuntimeError("bucket on fire")

    result, order = _run_delete_account(monkeypatch, _boom)

    assert result["success"] is True
    assert order == ["s3", "db"], "the account must still be deleted after an S3 failure"
