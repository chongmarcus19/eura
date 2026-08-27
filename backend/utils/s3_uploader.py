"""
S3 Uploader for Temporary Image Hosting

Uploads images to S3 and generates short-lived presigned URLs for reverse search.
Images are automatically set to expire and can be deleted after use.

Keys are user-scoped (`reverse-search/{user_id}/...`) so that account deletion can
sweep them by prefix — see `services.storage.s3_storage.delete_user_objects`, which
covers this prefix as well as the persistent `closet/` one.

boto3 is imported LAZILY, matching `services/storage/s3_storage.py`. This is a leaf
module that everything loads, and `reverse_search_user_prefix` below is pure string
work that `delete_account` calls from inside an exception handler — importing boto3
to compute a prefix would let a log line break account deletion.
"""

import logging
import os
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# Every reverse-search temp object lives under this root, and under a per-user
# folder inside it.
REVERSE_SEARCH_ROOT = "reverse-search/"


def reverse_search_user_prefix(user_id: str) -> str:
    """Key prefix owning every reverse-search temp image for one user.

    Kept next to `upload_image`'s key construction (it is the only thing that
    builds these keys) on purpose — the two must not drift, or account deletion
    silently sweeps nothing. Mirrors `services.storage.s3_storage.user_prefix`,
    which does the same job for persistent closet crops.

    Pure string work, and reachable without boto3 — `delete_account`'s failure
    log calls this from inside an `except`, so it must not be able to raise.
    """
    return f"{REVERSE_SEARCH_ROOT}{user_id}/"


# Load environment variables
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


class S3Uploader:
    """
    Upload images to S3 and generate presigned URLs.

    Supports both IAM instance roles (recommended for EC2) and explicit credentials.

    Usage:
        uploader = S3Uploader(bucket_name="mira-temp-images")

        # Upload and get URL
        url = uploader.upload_image(image_bytes, user_id, expires_in=300)

        # Optional: Delete after use
        uploader.delete_image(url)
    """

    def __init__(
        self, bucket_name: str = None, region: str = None, aws_access_key: str = None, aws_secret_key: str = None
    ):
        """
        Initialize S3 uploader.

        Args:
            bucket_name: S3 bucket name (defaults to AWS_S3_BUCKET env var)
            region: AWS region (defaults to AWS_REGION or us-east-1)
            aws_access_key: AWS access key (optional, uses IAM role if not provided)
            aws_secret_key: AWS secret key (optional, uses IAM role if not provided)
        """
        self.bucket_name = bucket_name or os.getenv("AWS_S3_BUCKET")
        self.region = region or os.getenv("AWS_REGION", "us-east-1")

        if not self.bucket_name:
            raise ValueError("S3 bucket name required. Set AWS_S3_BUCKET env var or pass bucket_name")

        import boto3
        from botocore.exceptions import NoCredentialsError

        # Initialize S3 client
        # If no credentials provided, boto3 will use IAM instance role automatically
        session_kwargs = {"region_name": self.region}

        if aws_access_key and aws_secret_key:
            session_kwargs["aws_access_key_id"] = aws_access_key
            session_kwargs["aws_secret_access_key"] = aws_secret_key
        elif os.getenv("AWS_ACCESS_KEY_ID") and os.getenv("AWS_SECRET_ACCESS_KEY"):
            session_kwargs["aws_access_key_id"] = os.getenv("AWS_ACCESS_KEY_ID")
            session_kwargs["aws_secret_access_key"] = os.getenv("AWS_SECRET_ACCESS_KEY")

        try:
            self.s3_client = boto3.client("s3", **session_kwargs)
            logger.info(f"S3 client initialized for bucket: {self.bucket_name}")
        except NoCredentialsError:
            logger.error("No AWS credentials found. Set AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or use IAM role")
            raise

    def upload_image(
        self, image_bytes: bytes, user_id: str, expires_in: int = 300, content_type: str = "image/jpeg"
    ) -> str:
        """
        Upload image to S3 and return presigned URL.

        Args:
            image_bytes: Image data as bytes
            user_id: owner — scopes the object key so account deletion can find it.
                Required, not optional: these keys used to be
                `reverse-search/{timestamp}_{uuid}.jpg` with no user in them, which
                made per-user deletion provably impossible and forced the privacy
                policy to admit a hole it did not need to have.
            expires_in: URL expiration time in seconds (default: 5 minutes)
            content_type: MIME type of image

        Returns:
            Presigned URL (public for expires_in seconds)
        """
        if not user_id:
            raise ValueError("upload_image requires a user_id — unscoped keys cannot be deleted per user")

        from botocore.exceptions import ClientError

        # Generate unique filename
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        unique_id = uuid.uuid4().hex[:8]
        filename = f"{reverse_search_user_prefix(user_id)}{timestamp}_{unique_id}.jpg"

        try:
            # Upload to S3
            logger.info(f"Uploading image to s3://{self.bucket_name}/{filename}")

            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=filename,
                Body=image_bytes,
                ContentType=content_type,
                # Auto-delete after 1 hour (lifecycle rules can also handle this)
                Metadata={"uploaded-at": timestamp, "purpose": "reverse-search-temp", "user-id": str(user_id)},
            )

            # Generate presigned URL
            url = self.s3_client.generate_presigned_url(
                "get_object", Params={"Bucket": self.bucket_name, "Key": filename}, ExpiresIn=expires_in
            )

            logger.info(f"Image uploaded. Presigned URL expires in {expires_in}s")
            return url

        except ClientError as e:
            logger.error(f"Failed to upload to S3: {e}")
            raise

    def delete_image(self, presigned_url: str) -> bool:
        """
        Delete image from S3 using presigned URL.

        Args:
            presigned_url: The presigned URL returned from upload_image

        Returns:
            True if deleted successfully
        """
        from botocore.exceptions import ClientError

        try:
            # Extract key from presigned URL
            # Format: https://bucket.s3.region.amazonaws.com/key?params
            url_parts = presigned_url.split("?")[0]  # Remove query params
            key = url_parts.split(f"{self.bucket_name}.s3")[-1].split("amazonaws.com/")[-1]

            logger.info(f"Deleting s3://{self.bucket_name}/{key}")

            self.s3_client.delete_object(Bucket=self.bucket_name, Key=key)

            logger.info("Image deleted successfully")
            return True

        except ClientError as e:
            logger.error(f"Failed to delete from S3: {e}")
            return False

    def test_connection(self) -> bool:
        """
        Test S3 connection and bucket access.

        Returns:
            True if can access bucket
        """
        from botocore.exceptions import ClientError

        try:
            self.s3_client.head_bucket(Bucket=self.bucket_name)
            logger.info(f"✅ Successfully connected to S3 bucket: {self.bucket_name}")
            return True
        except ClientError as e:
            error_code = e.response["Error"]["Code"]
            if error_code == "404":
                logger.error(f"❌ Bucket {self.bucket_name} does not exist")
            elif error_code == "403":
                logger.error(f"❌ Access denied to bucket {self.bucket_name}")
            else:
                logger.error(f"❌ S3 error: {e}")
            return False


# Convenience function
def upload_temp_image(image_bytes: bytes, user_id: str, expires_in: int = 300) -> str:
    """
    Quick upload function using default configuration.

    Args:
        image_bytes: Image data
        user_id: owner — scopes the object key (see S3Uploader.upload_image)
        expires_in: URL expiration in seconds

    Returns:
        Presigned URL
    """
    uploader = S3Uploader()
    return uploader.upload_image(image_bytes, user_id, expires_in)
