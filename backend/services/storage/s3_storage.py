"""Persistent S3 storage for internal-closet garment crops.

`closet_db.add_item` (closet_db.py:963-969) stores lightweight URL references instead of
image bytes when `S3_BUCKET_NAME` is set, calling:

    from services.storage.s3_storage import upload_image as s3_upload
    image_url         = s3_upload(image_data,         user_id, item_id, "original")
    display_image_url = s3_upload(display_image_data, user_id, item_id, "display")

That module did not exist — this supplies it.

Distinct from `utils/s3_uploader.py`, which handles *temporary* reverse-search images
(presigned URLs, ~300s TTL, `reverse-search/{user_id}/` keys, auto-deleted). Closet crops are
PERSISTENT: their URL lives long-term in `closet_items.image_url`/`display_image_url`, so it
must not expire. We therefore reuse `S3Uploader`'s credential/IAM-role/region init but write a
durable object under a stable `closet/{user_id}/{item_id}/{variant}` key and return a durable
virtual-hosted URL.

Account deletion, though, lives HERE for both — `delete_user_objects` sweeps the temp
prefix as well, because a crashed lookup can leave one of those objects behind. See
`deletion_targets`.

boto3 is imported LAZILY (inside the call, mirroring closet_db's gated import), so importing
this module never requires boto3 — the dependency only bites when S3 is actually configured.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# Match closet_db.add_item's compression target (compress_image -> JPEG).
_CONTENT_TYPE = "image/jpeg"
VARIANTS = ("original", "display")

# One boto3 client per process (client construction is not free); populated lazily.
_uploader = None


def _resolve_bucket() -> str:
    """Bucket name for closet crops. `S3_BUCKET_NAME` is the gate closet_db checks; fall back
    to `AWS_S3_BUCKET` (what utils/s3_uploader.py defaults to) so both conventions work."""
    bucket = os.getenv("S3_BUCKET_NAME") or os.getenv("AWS_S3_BUCKET")
    if not bucket:
        raise ValueError("S3 bucket not configured. Set S3_BUCKET_NAME (or AWS_S3_BUCKET).")
    return bucket


def _get_uploader():
    """Lazily construct and cache an S3Uploader, reusing its IAM/credential/region init.

    Imported here (not at module top) so `import services.storage.s3_storage` succeeds without
    boto3 installed; boto3 is only needed once an actual upload happens (S3 configured)."""
    global _uploader
    if _uploader is None:
        from utils.s3_uploader import S3Uploader

        _uploader = S3Uploader(bucket_name=_resolve_bucket())
    return _uploader


def _object_url(bucket: str, region: str, key: str) -> str:
    """Durable virtual-hosted-style S3 URL (no expiry, unlike the temp uploader's presigned URL).

    Assumes the bucket policy grants the intended reader access (public-read, CloudFront, or
    IAM) — the internal closet is never user-facing, so these URLs are for internal reference.
    Bucket-access posture is a deployment decision (founder-lane)."""
    return f"https://{bucket}.s3.{region}.amazonaws.com/{key}"


def upload_image(image_bytes: bytes, user_id: str, item_id: str, variant: str = "original") -> str:
    """Upload one closet garment crop to S3 and return a durable URL.

    Args:
        image_bytes: JPEG bytes of the whitened crop (empty/None is a programming error).
        user_id: owner — scopes the object key.
        item_id: the closet_items PK — makes the key stable and collision-free.
        variant: "original" (full crop) or "display" (compressed preview).

    Returns:
        Durable https URL to store in closet_items.image_url / display_image_url.
    """
    # Validate before touching S3 (fail fast; keeps bad input from importing/hitting boto3).
    if not image_bytes:
        raise ValueError("upload_image called with empty image_bytes")
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")

    uploader = _get_uploader()
    key = f"closet/{user_id}/{item_id}/{variant}.jpg"
    uploader.s3_client.put_object(
        Bucket=uploader.bucket_name,
        Key=key,
        Body=image_bytes,
        ContentType=_CONTENT_TYPE,
        Metadata={
            "user-id": str(user_id),
            "item-id": str(item_id),
            "variant": variant,
            "purpose": "closet-crop",
        },
    )
    url = _object_url(uploader.bucket_name, uploader.region, key)
    logger.info("Uploaded closet crop to s3://%s/%s", uploader.bucket_name, key)
    return url


def user_prefix(user_id: str) -> str:
    """Key prefix owning every closet crop for one user.

    Kept next to `upload_image`'s key construction on purpose — the two must not
    drift, or account deletion silently sweeps nothing. Note this is
    `closet/{user_id}/`, NOT `{user_id}/`.
    """
    return f"closet/{user_id}/"


def reverse_search_prefix(user_id: str) -> str:
    """`utils.s3_uploader.reverse_search_user_prefix`, reachable without importing it.

    That module imports boto3 at the top; this one deliberately does not, so callers
    (api/routes/user.py's failure log, for one) can name the prefix without making
    boto3 a hard import-time dependency of a route module.
    """
    from utils.s3_uploader import reverse_search_user_prefix

    return reverse_search_user_prefix(user_id)


def deletion_targets(user_id: str) -> list[tuple[str, str]]:
    """Every (bucket, prefix) pair that account deletion has to sweep for one user.

    Two kinds of object are written per user, and they are NOT necessarily in the
    same bucket:

      closet/{user_id}/...          persistent garment crops (this module)
      reverse-search/{user_id}/...  temporary product-lookup images
                                    (utils/s3_uploader.py)

    The reverse-search objects are short-lived by design and deleted in a
    `finally` after each lookup, but "deleted in a finally" is not a guarantee —
    a crashed process leaves one behind. They used to be keyed
    `reverse-search/{timestamp}_{uuid}.jpg` with no user in the key at all, which
    made per-user deletion impossible and would have forced the privacy policy to
    publish a permanent admission that deletion could not reach them. The key
    carries the user now, so the sweep can.

    Deduped, because the two buckets are usually the same one: closet crops read
    S3_BUCKET_NAME (falling back to AWS_S3_BUCKET) and temp images read
    AWS_S3_BUCKET, so a single-bucket deployment must not be scanned twice.
    """
    closet_bucket = _resolve_bucket()
    # Mirror S3Uploader.__init__'s default; fall back to the closet bucket so a
    # deployment that only sets S3_BUCKET_NAME still gets swept.
    temp_bucket = os.getenv("AWS_S3_BUCKET") or closet_bucket

    targets = [
        (closet_bucket, user_prefix(user_id)),
        (temp_bucket, reverse_search_prefix(user_id)),
    ]
    # dict.fromkeys, not set(), so the closet sweep stays first and the order is
    # stable for tests and for reading the logs.
    return list(dict.fromkeys(targets))


def delete_user_objects(user_id: str) -> int:
    """Delete every S3 object belonging to one user. Returns the object count.

    Covers both prefixes named by `deletion_targets` — persistent closet crops and
    any reverse-search temp image that outlived its cleanup.

    Called on account deletion (api/routes/user.py). The DB rows carry the only
    record of which keys exist, so this must run BEFORE the users cascade — once
    closet_items is gone, nothing points at the objects and the prefix scan is
    the only way to find them at all.

    Raises whatever boto3 raises. The caller decides what a failure means; see
    delete_account, which logs and proceeds rather than blocking the deletion.
    """
    uploader = _get_uploader()
    paginator = uploader.s3_client.get_paginator("list_objects_v2")
    deleted = 0

    for bucket, prefix in deletion_targets(user_id):
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if not keys:
                continue
            # DeleteObjects caps at 1000 keys per call; paginate() already yields at
            # most 1000 per page, but chunk anyway so the cap is enforced here rather
            # than inherited from a paginator default that could change.
            for start in range(0, len(keys), 1000):
                batch = keys[start : start + 1000]
                response = uploader.s3_client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
                errors = response.get("Errors") or []
                if errors:
                    # Partial failure is not an exception from boto3 — it comes back
                    # in the payload, so an unchecked call looks like success.
                    raise RuntimeError(f"S3 delete failed for {len(errors)} object(s) under {prefix}: {errors[:3]}")
                deleted += len(batch)

        logger.info("Swept s3://%s/%s", bucket, prefix)

    logger.info("Deleted %d S3 object(s) for user %s", deleted, user_id)
    return deleted
