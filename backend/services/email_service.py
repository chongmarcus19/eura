"""
Email service for Eura/Mira backend: password resets and mart emails.

TWO PROVIDERS, ONE SWITCH. Amazon SES when SES_ACCESS_KEY_ID + SES_SECRET_ACCESS_KEY are
set; otherwise SendGrid (the old provider, kept only until SES is confirmed live — its
free plan ran out, so it now rejects every send). Every caller goes through send_email,
so the switch happens in one place.

SES keys have their own names, not AWS_ACCESS_KEY_ID: boto3 would hand the standard names
to every AWS client in the process. SES_FROM_EMAIL must be on the verified eura.style
domain identity.

Never raises: a failed email must not fail the request that triggered it. Callers get
False and decide what that means (mart publish rolls back on it).
"""

import logging
import os

logger = logging.getLogger(__name__)

SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY")
FROM_EMAIL = os.getenv("FROM_EMAIL", "noreply@eura.style")
SES_FROM_EMAIL = os.getenv("SES_FROM_EMAIL", "Eura <hello@eura.style>")
SES_REGION = os.getenv("SES_REGION", "us-east-1")
APP_NAME = "Eura"
# Base URL for password reset links (the iOS app or a web page)
RESET_URL_BASE = os.getenv("RESET_URL_BASE", "https://eura.style/reset-password")


def _ses_client():
    key, secret = os.getenv("SES_ACCESS_KEY_ID"), os.getenv("SES_SECRET_ACCESS_KEY")
    if not (key and secret):
        return None
    import boto3

    return boto3.client("sesv2", region_name=SES_REGION, aws_access_key_id=key, aws_secret_access_key=secret)


def _get_client():
    """Lazy-load SendGrid client (fallback when SES isn't configured)."""
    if not SENDGRID_API_KEY:
        return None
    try:
        from sendgrid import SendGridAPIClient

        return SendGridAPIClient(SENDGRID_API_KEY)
    except ImportError:
        logger.warning("sendgrid package not installed")
        return None


def _send_ses(client, to_email: str, subject: str, html_content: str, text_content: str, reply_to: str | None) -> bool:
    request = {
        "FromEmailAddress": SES_FROM_EMAIL,
        "Destination": {"ToAddresses": [to_email]},
        "Content": {
            "Simple": {
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": text_content, "Charset": "UTF-8"},
                    "Html": {"Data": html_content, "Charset": "UTF-8"},
                },
            }
        },
    }
    if reply_to:
        request["ReplyToAddresses"] = [reply_to]
    client.send_email(**request)  # raises on any rejection
    return True


def _send_sendgrid(
    client, to_email: str, subject: str, html_content: str, text_content: str, reply_to: str | None
) -> bool:
    from sendgrid.helpers.mail import Mail

    message = Mail(
        from_email=FROM_EMAIL,
        to_emails=to_email,
        subject=subject,
        html_content=html_content,
        plain_text_content=text_content,
    )
    if reply_to:
        message.reply_to = reply_to
    response = client.send(message)
    if response.status_code in (200, 201, 202):
        return True
    logger.error(f"SendGrid returned {response.status_code} for {subject!r}")
    return False


def send_email(to_email: str, subject: str, html_content: str, text_content: str, reply_to: str | None = None) -> bool:
    """Send one transactional email. Returns True if the provider accepted it.

    `reply_to`: where replies go when that isn't the From address.
    """
    ses = _ses_client()
    client = None if ses else _get_client()
    if not (ses or client):
        logger.warning(f"Email not sent (no provider configured): {subject!r}")
        return False
    provider = "ses" if ses else "sendgrid"
    try:
        if ses:
            ok = _send_ses(ses, to_email, subject, html_content, text_content, reply_to)
        else:
            ok = _send_sendgrid(client, to_email, subject, html_content, text_content, reply_to)
    except Exception as e:
        logger.error(f"Failed to send {subject!r} via {provider}: {e}")
        return False
    if ok:
        logger.info(f"Email sent via {provider}: {subject!r}")
    return ok


def send_password_reset_email(to_email: str, reset_token: str, user_name: str | None = None) -> bool:
    """
    Send a password reset email with the reset token/link.

    Returns True if sent successfully, False otherwise.
    """
    reset_link = f"{RESET_URL_BASE}?token={reset_token}"
    greeting = f"Hi {user_name}," if user_name else "Hi,"

    subject = f"{APP_NAME} — Reset Your Password"

    html_content = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 480px; margin: 0 auto; padding: 40px 20px;">
        <h2 style="font-family: 'Playfair Display', Georgia, serif; font-size: 24px; color: #1a1a1a; margin-bottom: 24px;">{APP_NAME}</h2>
        <p style="color: #333; font-size: 16px; line-height: 1.6;">{greeting}</p>
        <p style="color: #333; font-size: 16px; line-height: 1.6;">We received a request to reset your password. Click the button below to choose a new one:</p>
        <div style="text-align: center; margin: 32px 0;">
            <a href="{reset_link}" style="display: inline-block; background: #1a1a1a; color: #fff; padding: 14px 32px; border-radius: 50px; text-decoration: none; font-size: 16px; font-weight: 500;">Reset Password</a>
        </div>
        <p style="color: #666; font-size: 14px; line-height: 1.6;">This link expires in 24 hours. If you didn't request a password reset, you can safely ignore this email.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 32px 0;">
        <p style="color: #999; font-size: 12px;">© {APP_NAME} — AI-Powered Personal Styling</p>
    </div>
    """

    text_content = f"""{greeting}

We received a request to reset your {APP_NAME} password.

Reset your password: {reset_link}

This link expires in 24 hours. If you didn't request this, ignore this email.

— {APP_NAME}
"""

    return send_email(to_email, subject, html_content, text_content)
