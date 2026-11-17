"""Tell the founders a mart request landed, so the 48h clock is visible from minute one.

Recipients come from MARTS_ALERT_EMAILS (comma-separated). Unset = no alert, logged once
per call: a missing alert must never fail or slow the submission, which is why this runs
as a background task after the response has gone out.
"""

from __future__ import annotations

import html
import logging
import os

from services.mart_intake.store import Submission

logger = logging.getLogger(__name__)

# Founders' inbox. Replies go here whatever address the email is sent from.
DEFAULT_REPLY_TO = "eurastyleai@gmail.com"


def _recipients() -> list[str]:
    raw = os.getenv("MARTS_ALERT_EMAILS", "")
    return [e.strip() for e in raw.split(",") if e.strip()]


def _price(v: int | None) -> str:
    return f"up to ${v}/piece" if v else "any price"


def alert_founders(submission_id: str, sub: Submission, marts: list[dict[str, str]], photos: int) -> None:
    to = _recipients()
    if not to:
        logger.info(f"[MART_INTAKE] no MARTS_ALERT_EMAILS set; submission {submission_id} not announced")
        return

    from services.email_service import send_email

    groups = sub.mart_groups()
    blocks_text, blocks_html = [], []
    for mart, members in zip(marts, groups):
        rows = []
        for i in members:
            line = sub.lines[i]
            detail = _price(line.max_price_usd)
            if line.answer:
                detail += f" · {line.question or 'answer'}: {line.answer}"
            rows.append((line.label, detail))
        blocks_text.append(f"• {mart['name']}\n" + "\n".join(f"    {label} ({detail})" for label, detail in rows))
        blocks_html.append(
            f"<li><strong>{html.escape(mart['name'])}</strong><ul>"
            + "".join(f"<li>{html.escape(label)} <em>({html.escape(detail)})</em></li>" for label, detail in rows)
            + "</ul></li>"
        )

    extras = [f"Email: {sub.email}"]
    if sub.sizes:
        extras.append(f"Sizes: {sub.sizes}")
    if sub.boards:
        extras.append(f"Pinterest boards: {len(sub.boards)}")
    if photos:
        extras.append(f"Photos: {photos}")
    if sub.hook:
        extras.append(f"Ad hook: {sub.hook}")
    if sub.utm:
        extras.append("UTM: " + ", ".join(f"{k}={v}" for k, v in sub.utm.items()))
    extras.append(f"Submission: {submission_id}")

    n = len(marts)
    subject = f"New mart request: {marts[0]['name'][:60]}" + (f" (+{n - 1} more)" if n > 1 else "")
    text = "Due within 48 hours.\n\n" + "\n".join(blocks_text) + "\n\n" + "\n".join(extras)
    body = (
        "<p>Due within 48 hours.</p><ul>"
        + "".join(blocks_html)
        + "</ul><p>"
        + "<br>".join(html.escape(e) for e in extras)
        + "</p>"
    )
    for addr in to:
        send_email(addr, subject, body, text)


def delivery_content(link: str, personal_message: str | None = None) -> tuple[str, str, str]:
    """Build the same email for the admin preview and delivery."""
    note = (personal_message or "").strip()
    subject = "Your Eura Mart is ready"
    opening = (
        "Thank you so much for trying out Eura! We’ve put together your Mart and would love to hear what you think."
    )
    updates = (
        "This is your Mart, so you’re in charge of what we look for. "
        "Tell us what you like or want to change, and opt in to updates if you’d like us to keep finding new pieces for you."
    )
    paragraphs = ["Hey,", opening, f"Open your Mart: {link}", updates]
    if note:
        paragraphs.append(note)
    paragraphs.append("— Eura team\neura.style")
    text = "\n\n".join(paragraphs)
    note_html = f"<p>{html.escape(note).replace(chr(10), '<br>')}</p>" if note else ""
    body = (
        f"<p>Hey,</p><p>{html.escape(opening)}</p>"
        f'<p><a href="{html.escape(link, quote=True)}">Open your Mart</a></p>'
        f"<p>{html.escape(updates)}</p>{note_html}"
        '<p>— Eura team<br><a href="https://eura.style">eura.style</a></p>'
    )
    return subject, body, text


def send_delivery(mart: dict, link: str, personal_message: str | None = None) -> bool:
    """Email the customer their Mart. Returns False if SES didn't accept it."""
    from services.email_service import send_email

    subject, body, text = delivery_content(link, personal_message)
    # The mart page tells people to reply to this email; replies go to the founders' inbox.
    return send_email(mart["email"], subject, body, text, reply_to=os.getenv("MARTS_REPLY_TO", DEFAULT_REPLY_TO))


def send_refresh(mart: dict, link: str) -> bool:
    from services.email_service import send_email

    name = mart["name"]
    subject = f"New finds for your mart: {name[:60]}"
    text = f"We found {mart['approved']} new picks for your mart, {name}.\n\nOpen your mart: {link}\n\nYou can turn off updates on your mart page.\n\n— Eura Team"
    body = (
        f"<p>We found {mart['approved']} new picks for <strong>{html.escape(name)}</strong>.</p>"
        f'<p><a href="{html.escape(link, quote=True)}">Open your mart</a></p>'
        "<p>You can turn off updates on your mart page.</p><p>— Eura Team</p>"
    )
    return send_email(mart["email"], subject, body, text, reply_to=os.getenv("MARTS_REPLY_TO", DEFAULT_REPLY_TO))
