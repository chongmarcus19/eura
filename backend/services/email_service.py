"""
Email service for Eura/Mira backend.
Uses SendGrid for transactional email (password resets, notifications).
"""

import logging
import os

logger = logging.getLogger(__name__)

SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY")
FROM_EMAIL = os.getenv("FROM_EMAIL", "noreply@eura.style")
APP_NAME = "Eura"
# Base URL for password reset links (the iOS app or a web page)
RESET_URL_BASE = os.getenv("RESET_URL_BASE", "https://eura.style/reset-password")


def _get_client():
    """Lazy-load SendGrid client."""
    if not SENDGRID_API_KEY:
        logger.warning("SENDGRID_API_KEY not set — emails will not be sent")
        return None
    try:
        from sendgrid import SendGridAPIClient

        return SendGridAPIClient(SENDGRID_API_KEY)
    except ImportError:
        logger.warning("sendgrid package not installed")
        return None


def send_password_reset_email(to_email: str, reset_token: str, user_name: str | None = None) -> bool:
    """
    Send a password reset email with the reset token/link.

    Returns True if sent successfully, False otherwise.
    """
    client = _get_client()
    if not client:
        logger.warning(f"Email not sent (no client) for {to_email} — token generated but undeliverable")
        return False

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

    try:
        from sendgrid.helpers.mail import Mail

        message = Mail(
            from_email=FROM_EMAIL,
            to_emails=to_email,
            subject=subject,
            html_content=html_content,
            plain_text_content=text_content,
        )
        response = client.send(message)
        if response.status_code in (200, 201, 202):
            logger.info(f"Password reset email sent to {to_email}")
            return True
        else:
            logger.error(f"SendGrid returned {response.status_code}: {response.body}")
            return False
    except Exception as e:
        logger.error(f"Failed to send password reset email to {to_email}: {e}")
        return False


def send_email(to_email: str, subject: str, html_content: str, text_content: str, reply_to: str | None = None) -> bool:
    """Send one transactional email. Returns True if SendGrid accepted it.

    Generic sibling of send_password_reset_email, for callers that build their own body
    (mart intake alerts, mart delivery). Never raises: a failed email must not fail the
    request that triggered it, so callers get False and decide what that means.

    `reply_to`: where replies go when that isn't FROM_EMAIL (which must stay a
    SendGrid-verified sender, or every email fails).
    """
    client = _get_client()
    if not client:
        logger.warning(f"Email not sent (no client): {subject!r}")
        return False
    try:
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
    except Exception as e:
        logger.error(f"Failed to send {subject!r}: {e}")
        return False
