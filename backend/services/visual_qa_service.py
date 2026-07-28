"""Visual QA pipeline — founders text outfit photos, Eura's take lands in a shared Sheet.

Flow (spec: EURA visual-QA weekend build):
    MMS -> Twilio webhook -> api/routes/visual_qa.py -> process_inbound_mms() here
      1. download the image from Twilio's media URL
      2. store it in S3 under visual_qa/ (durable link for the Sheet)
      3. run the photo through the REAL coaching pipeline — a fresh MiraController per
         photo, frame landed via camera_transport.receive_invocation_frame (the exact
         prod frame-arrival path: Camera Mode + set_frame + speculative pre-score),
         then process_user_request(). No custom scoring prompt: the rate path fires
         methods/rating.score_outfit_from_photo itself, same as a phone turn.
      4. append a review row to the founders' Google Sheet

Every external surface (download / upload / evaluate / sheet) is an injectable seam so
the whole orchestration unit-tests offline. Google + Twilio clients import lazily —
the module must stay importable in environments without those packages.

The QA user lives at a deterministic UUID and carries ONE shared wide-range,
FOUNDER-AUTHORED taste profile (via VISUAL_QA_TASTE_JSON — see qa_taste); taste
stays NULL until that text exists. Each photo gets a FRESH controller + session id:
evaluations must not bleed conversation state into each other. Nothing here is
cached in hume.py's controller registry, so live sessions are untouched.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import uuid
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

QA_USER_SLUG = "test_visual_qa"
# Deterministic so redeploys/seed-races converge on one row. The test_ prefix keeps
# it inside the harness cleanup namespace, like the sim personas.
QA_USER_ID = str(uuid.uuid5(uuid.NAMESPACE_URL, "eura://visual-qa/test_visual_qa"))

DEFAULT_PROMPT = "How does this look?"

_GOOGLE_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# The QA taste profile is ONE SHARED WIDE-RANGE profile, FOUNDER-AUTHORED (CD #341c:
# neutral rejected — it drags every photo toward "clean versatile basics" and logs
# persona mismatch as coaching failure). Wahab writes the three labels, user_phrasing
# and anchor in his own words (same rule as the brand graph: not CC-generated, not
# CD-generated) and ships it via VISUAL_QA_TASTE_JSON. Until it lands, taste stays
# NULL — no placeholder ever enters the DB, so the founder text can seed cleanly
# through the NULL-guard whenever it arrives. Confidence is pinned at 0.7: above the
# 0.5 elicitation gate, or every row is wasted on her asking questions.
QA_TASTE_CONFIDENCE = 0.7


def qa_taste() -> dict | None:
    """Founder-authored taste from VISUAL_QA_TASTE_JSON (JSON object with
    practical/aspirational/emotional, user_phrasing, synthesized_anchor), with
    confidence pinned. None (and a loud warning) until that text exists."""
    raw = os.getenv("VISUAL_QA_TASTE_JSON", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed:
                return {**parsed, "confidence": QA_TASTE_CONFIDENCE}
            logger.error("[VISUAL_QA] VISUAL_QA_TASTE_JSON must be a non-empty JSON object — taste NOT seeded")
        except json.JSONDecodeError:
            logger.error("[VISUAL_QA] VISUAL_QA_TASTE_JSON is not valid JSON — taste NOT seeded")
    else:
        logger.warning(
            "[VISUAL_QA] founder-authored profile not set (VISUAL_QA_TASTE_JSON) — QA user has no taste "
            "identity; rows are NOT reviewable until it lands (first live use is gated on it, board #341c)"
        )
    return None


# known_facts is identity-only in prod (wardrobe/preferences live elsewhere), so the
# neutral persona seeds only identity + life context here; style leanings ride
# taste_identity above.
VISUAL_QA_KNOWN_FACTS = {
    "age_range": "mid-20s",
    "build": "average",
    "occupation": "casual office job",
    "life_context": "goes out with friends on weekends",
}


def _normalize_phone(phone: str) -> str:
    """Digits only. Twilio may send E.164 or not; the env var may be typed with
    spaces/dashes/parens — a format mismatch must not silently drop a founder."""
    return re.sub(r"\D", "", phone or "")


def founder_for(phone: str) -> str | None:
    """Map a sender phone to a founder name via VISUAL_QA_FOUNDER_PHONES.

    Format: "+15551234567:wahab,+15559876543:marcus". Both sides are normalized to
    digits before comparing. Unknown numbers return None and the webhook drops the
    message — the QA number is not a public inbox.
    """
    normalized = _normalize_phone(phone)
    if not normalized:
        return None
    raw = os.getenv("VISUAL_QA_FOUNDER_PHONES", "")
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair or ":" not in pair:
            continue
        number, name = pair.split(":", 1)
        if _normalize_phone(number) == normalized:
            return name.strip()
    return None


# --------------------------------------------------------------------------- #
# QA user seeding
# --------------------------------------------------------------------------- #
def ensure_qa_user(db=None) -> str:
    """Create the QA user if absent. Idempotent; never clobbers an existing profile
    (founders may hand-tune the persona in the DB — a redeploy must not reset it)."""
    from psycopg2.extras import Json

    if db is None:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()

    import psycopg2.errors

    # INSERT in its own transaction: an email-unique collision (a stale row holding
    # test_visual_qa@test.local under a DIFFERENT user_id) must not poison the
    # profile updates below with InFailedSqlTransaction.
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO users (user_id, name, email) VALUES (%s, %s, %s) ON CONFLICT (user_id) DO NOTHING",
                (QA_USER_ID, QA_USER_SLUG, f"{QA_USER_SLUG}@test.local"),
            )
    except psycopg2.errors.UniqueViolation:
        logger.error(
            "[VISUAL_QA] a STALE users row owns %s@test.local under a different user_id — "
            "the QA user cannot seed and every evaluation runs cold (no taste, no memory writes). "
            "Fix once with: DELETE FROM users WHERE email = '%s@test.local' AND user_id <> '%s';",
            QA_USER_SLUG,
            QA_USER_SLUG,
            QA_USER_ID,
        )
        return QA_USER_ID

    with db.get_connection() as conn:
        cursor = conn.cursor()
        taste = qa_taste()
        if taste is not None:
            cursor.execute(
                "UPDATE users SET taste_identity = %s WHERE user_id = %s AND taste_identity IS NULL",
                (Json(taste), QA_USER_ID),
            )
        cursor.execute(
            "UPDATE users SET known_facts = %s WHERE user_id = %s AND (known_facts IS NULL OR known_facts = '{}'::jsonb)",
            (Json(VISUAL_QA_KNOWN_FACTS), QA_USER_ID),
        )
    return QA_USER_ID


# --------------------------------------------------------------------------- #
# Twilio media download
# --------------------------------------------------------------------------- #
async def download_twilio_media(media_url: str) -> bytes:
    """Twilio media URLs need account credentials and expire — download immediately."""
    import httpx

    sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    token = os.getenv("TWILIO_AUTH_TOKEN", "")
    async with httpx.AsyncClient(follow_redirects=True, timeout=30.0) as client:
        resp = await client.get(media_url, auth=(sid, token))
        resp.raise_for_status()
        return resp.content


# --------------------------------------------------------------------------- #
# Image storage (Drive, as the mira account) + Sheets — callers run these off-loop
# --------------------------------------------------------------------------- #
def _google_credentials():
    """Service-account creds for SHEETS writes (GOOGLE_SA_CREDENTIALS, JSON or path)."""
    raw = os.getenv("GOOGLE_SA_CREDENTIALS", "").strip()
    if not raw:
        return None
    from google.oauth2 import service_account

    if raw.startswith("{"):
        return service_account.Credentials.from_service_account_info(json.loads(raw), scopes=_GOOGLE_SCOPES)
    return service_account.Credentials.from_service_account_file(raw, scopes=_GOOGLE_SCOPES)


def _drive_oauth_credentials():
    """OAuth creds acting AS the mira Google account for Drive uploads.

    A service account cannot own Drive files (zero storage quota), so uploads run
    as the real account instead: a one-time consent (scripts/visual_qa_drive_auth.py)
    mints a refresh token, photos land in the mira account's own Drive and count
    against its ordinary 15GB. Scope is drive.file — the token can only touch
    files/folders this app itself created, nothing else in the account.
    """
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        return None
    from google.oauth2.credentials import Credentials

    return Credentials(
        None,
        refresh_token=refresh_token,
        client_id=client_id,
        client_secret=client_secret,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )


def _compress_image(image_bytes: bytes, mime_type: str, max_side: int = 1600, quality: int = 85) -> tuple[bytes, str]:
    """Storage insurance: cap the longest side and re-encode as JPEG.

    MMS photos usually arrive pre-compressed (~70-500KB), so most pass through
    untouched; this only guards the occasional full-size original. Any failure
    returns the original bytes — a photo must never be lost to its own thumbnail.
    """
    try:
        from io import BytesIO

        from PIL import Image

        img = Image.open(BytesIO(image_bytes))
        if max(img.size) <= max_side and len(image_bytes) <= 500_000:
            return image_bytes, mime_type or "image/jpeg"
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, mime_type or "image/jpeg"


def upload_qa_image(image_bytes: bytes, filename: str, mime_type: str) -> str:
    """Upload the photo to the mira account's Drive QA folder; return the view link.

    The folder MUST be the one the auth script created (drive.file scope can't see
    hand-made folders). Returns "" when OAuth/folder isn't configured — the Sheet
    row still lands, just without a link.
    """
    folder_id = os.getenv("VISUAL_QA_DRIVE_FOLDER_ID", "")
    creds = _drive_oauth_credentials()
    if not folder_id or creds is None:
        logger.warning(
            "[VISUAL_QA] Drive OAuth not configured (GOOGLE_OAUTH_CLIENT_ID/SECRET/REFRESH_TOKEN + "
            "VISUAL_QA_DRIVE_FOLDER_ID from scripts/visual_qa_drive_auth.py) — row will have no image link"
        )
        return ""

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaInMemoryUpload

    body, mime = _compress_image(image_bytes, mime_type)
    service = build("drive", "v3", credentials=creds, cache_discovery=False)
    media = MediaInMemoryUpload(body, mimetype=mime)
    file = (
        service.files()
        .create(body={"name": filename, "parents": [folder_id]}, media_body=media, fields="id,webViewLink")
        .execute()
    )
    logger.info(f"[VISUAL_QA] uploaded photo to Drive ({filename}, {len(body)} bytes)")
    return file.get("webViewLink", "")


# Machine columns contiguous, human columns far right (CD #341d): evidence then
# judgment, and export is one machine block + one human block.
SHEET_COLUMNS = [
    # A-D intake
    "Date",
    "Sender",
    "Image",
    "Sender Note",
    # E-H Call 1 (the product brain)
    "Score",
    "Vision Read",
    "Eura's Take",
    "Knowledge Fired",
    # I-R Call 2 (structured eval; order mirrors STRUCTURED_EVAL_FIELDS)
    "Verdict",
    "What Breaks",
    "Fix",
    "Execution Score",
    "Read Confidence",
    "Direction Read",
    "What's Carrying It",
    "Occasion Read",
    "Taste Directions",
    "Proportion Note",
    # S-W founder review (Pre-Verdict is recorded blind at send time — see the
    # PRE_VERDICT_DELIMITER split in process_inbound_mms)
    "Pre-Verdict",
    "Agree?",
    "What's Wrong",
    "Should Have Said",
    "Fix Destination",
]

# MMS body split (CD #341e): text before the delimiter is the utterance that reaches
# Eura; text after it is the founder's blind pre-verdict and NEVER enters the
# coaching prompt. E.g. "how's this for a wedding? // no - jacket too long".
PRE_VERDICT_DELIMITER = "//"


def append_qa_row(row: list) -> None:
    sheet_id = os.getenv("VISUAL_QA_SHEET_ID", "")
    creds = _google_credentials()
    if not sheet_id or creds is None:
        raise RuntimeError("Visual QA Sheet not configured (VISUAL_QA_SHEET_ID / GOOGLE_SA_CREDENTIALS)")

    from googleapiclient.discovery import build

    sheet_name = os.getenv("VISUAL_QA_SHEET_NAME", "Visual QA")
    service = build("sheets", "v4", credentials=creds, cache_discovery=False)
    service.spreadsheets().values().append(
        spreadsheetId=sheet_id,
        range=f"{sheet_name}!A:W",
        valueInputOption="USER_ENTERED",
        body={"values": [row]},
    ).execute()


# --------------------------------------------------------------------------- #
# Call 2 — structured eval (fixed question list, independent of the coaching turn)
# --------------------------------------------------------------------------- #
# Field order = Sheet column order (CD #341d: verdict/what_breaks/fix lead — they are
# what the founder agrees or disagrees with; evidence fields follow).
STRUCTURED_EVAL_FIELDS = [
    "verdict",
    "what_breaks",
    "fix",
    "execution_score",
    "read_confidence",
    "direction_read",
    "whats_carrying_it",
    "occasion_read",
    "taste_directions",
    "proportion_note",
]

_EVAL_SYSTEM = (
    "You are a senior personal stylist doing quality-assurance review of outfit photos. "
    "You judge the garments and the styling, never the body. You are specific and "
    "opinionated — name pieces, colors, and interactions, not generalities. You always "
    "answer in strict JSON with exactly the requested keys."
)

# Fully independent second read (CD #341b): no knowledge-layer context of any kind —
# disagreement with Call 1 is the instrument, and slug names the judge can't read
# would only invite confabulated critique.
_EVAL_PROMPT = """Evaluate the outfit in this photo by answering a fixed question list.

The wearer asked: "{question}"

Answer in JSON with EXACTLY these keys:
- "verdict": is it working? One of exactly: "yes", "almost", "no".
- "what_breaks": the weakest element — what undercuts the direction. If nothing, say "nothing significant".
- "fix": the single highest-leverage change — one concrete swap or adjustment, not a list. If the outfit is working, say "nothing — this is working". Do not invent a change to have something to say.
- "execution_score": integer 1-10 — how well the outfit executes its own direction.
- "read_confidence": one of exactly "high", "medium", "low" — how clearly you can actually see the outfit in this photo (framing, lighting, crop). Say "low" rather than guessing at garments you cannot see.
- "direction_read": what direction is this outfit going for? Name the style intent in one sentence (e.g. "relaxed workwear — going for rugged utility").
- "whats_carrying_it": the strongest element — the piece or interaction doing the most work.
- "occasion_read": where this outfit belongs (e.g. "casual weekend / errands", "smart casual office", "date night").
- "taste_directions": array of 1-3 taste directions it sits in (e.g. ["rugged casual", "americana"], ["old money"], ["streetwear"]).
- "proportion_note": one observation about how the garments relate to each other and to the frame — lengths, breaks, volume balance of the pieces. Comment on the garment relationships only, never on the body itself.

Judge from the image first and form your own view. Do not soften the verdict — "almost" means one fix away, "no" means the direction fails."""


def _normalize_execution_score(value):
    try:
        score = float(value)
    except (TypeError, ValueError):
        return ""
    if not 1 <= score <= 10:
        return ""
    return int(score) if score.is_integer() else score


async def structured_eval(
    image_bytes: bytes,
    question: str = DEFAULT_PROMPT,
    *,
    llm_call: Callable | None = None,
) -> dict | None:
    """The second call per image: same photo, fixed question list, structured JSON.

    Deliberately NOT MiraController, and deliberately blind to Call 1's knowledge
    context — an independent read whose disagreement with Eura's coaching response
    is itself signal. Returns None when no key/LLM is available (the Sheet row
    lands with the structured columns blank).
    """
    if llm_call is None:
        if not os.getenv("OPENAI_API_KEY", ""):
            logger.warning("[VISUAL_QA] OPENAI_API_KEY not set — skipping structured eval")
            return None
        from services.llm import get_openai_client

        client = get_openai_client(model="gpt-4o")

        async def llm_call(prompt, image):
            return await client.analyze_with_vision_async(
                prompt,
                [image],
                max_tokens=700,
                # Row-over-row comparability is the value here, not variety (CD #341a).
                temperature=0.2,
                response_format={"type": "json_object"},
                system_message=_EVAL_SYSTEM,
            )

    prompt = _EVAL_PROMPT.format(question=question or DEFAULT_PROMPT)

    result = await llm_call(prompt, image_bytes)
    if not isinstance(result, dict):
        return None

    out = {}
    for field_name in STRUCTURED_EVAL_FIELDS:
        value = result.get(field_name)
        if field_name == "taste_directions":
            out[field_name] = [str(v) for v in value] if isinstance(value, list) else ([str(value)] if value else [])
        elif field_name == "verdict":
            verdict = str(value or "").strip().lower()
            out[field_name] = verdict if verdict in {"yes", "almost", "no"} else ""
        elif field_name == "read_confidence":
            confidence = str(value or "").strip().lower()
            out[field_name] = confidence if confidence in {"high", "medium", "low"} else ""
        elif field_name == "execution_score":
            out[field_name] = _normalize_execution_score(value)
        else:
            out[field_name] = str(value) if value is not None else ""
    return out


# --------------------------------------------------------------------------- #
# Coaching evaluation — the production pipeline, one fresh session per photo
# --------------------------------------------------------------------------- #
async def evaluate_photo(
    image_bytes: bytes,
    user_input: str = DEFAULT_PROMPT,
    *,
    controller_factory: Callable | None = None,
    frame_receiver: Callable | None = None,
) -> dict:
    """Land the frame the way prod does, ask Eura, and collect what she did.

    Returns {response, score, vision_read, intent, knowledge_count, knowledge_fired}.
    The score and vision read come from the rate handler's own score_outfit_from_photo
    result — the production camera prompt, not a reimplementation. knowledge_fired is
    the per-entry rule-slug list read from the turn record the selector notes into
    (ContextVar-scoped, so concurrent live voice turns can't cross-attribute).
    """
    from services.observability import turn_record

    if controller_factory is None:
        from controller.mira_controller import MiraController

        controller_factory = MiraController
    if frame_receiver is None:
        from controller.camera_transport import receive_invocation_frame

        frame_receiver = receive_invocation_frame

    # uuid suffix, not timestamp-only: Windows/coarse clocks can stamp two photos
    # in the same microsecond, and two evaluations must never share a session.
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    session_id = f"visual_qa_{stamp}_{uuid.uuid4().hex[:8]}"
    controller = controller_factory(user_id=QA_USER_ID, session_id=session_id, modality="voice")
    controller.init_fsm()
    frame_receiver(controller, image_bytes, log_tag="visual_qa")

    # Open a turn record so the knowledge selector's note(knowledge_selected=...)
    # lands somewhere we can read. Closed but NOT persisted — the Sheet is the QA
    # record; turn_records stays a live-session diagnostic.
    record = turn_record.begin_turn(session_id=session_id, user_id=QA_USER_ID, path="visual_qa")
    try:
        result = await controller.process_user_request(user_input or DEFAULT_PROMPT, return_full_result=True)
    finally:
        knowledge_fired = None
        if record is not None:
            fired = record.payload.get("knowledge_selected")
            if isinstance(fired, list):
                knowledge_fired = [str(r) for r in fired]
        turn_record.close(record)

    data = result.get("data") if isinstance(result, dict) else None
    if isinstance(data, list):  # multi-intent turn — take the scored payload
        data = next((d for d in data if isinstance(d, dict) and "score" in d), None)
    if not isinstance(data, dict):
        data = {}

    metrics = getattr(controller, "_pipeline_metrics", None) or {}
    return {
        "response": (result or {}).get("response", "") if isinstance(result, dict) else str(result),
        "score": data.get("score"),
        "vision_read": _format_vision_read(data),
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_entries"),
        "knowledge_fired": knowledge_fired,
    }


def _format_vision_read(score_result: dict) -> str:
    parts = []
    if score_result.get("reasoning"):
        parts.append(str(score_result["reasoning"]))
    if score_result.get("strengths"):
        parts.append("Strengths: " + "; ".join(str(s) for s in score_result["strengths"]))
    if score_result.get("improvements"):
        parts.append("Improvements: " + "; ".join(str(s) for s in score_result["improvements"]))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Orchestration — one row per media item, never raises (background task)
# --------------------------------------------------------------------------- #
async def process_inbound_mms(
    *,
    sender: str,
    media: list[tuple[str, str]],
    body: str = "",
    downloader: Callable[[str], Awaitable[bytes]] | None = None,
    uploader: Callable[[bytes, str, str], str] | None = None,
    evaluator: Callable[..., Awaitable[dict]] | None = None,
    structured: Callable[..., Awaitable[dict | None]] | None = None,
    appender: Callable[[list], None] | None = None,
    seeder: Callable[[], str] | None = None,
) -> int:
    """Process every media item on one MMS; returns the number of Sheet rows written.

    A failure in one step degrades that step (missing link, error text in the row)
    rather than losing the photo silently — the row IS the founder's visibility.
    """
    downloader = downloader or download_twilio_media
    uploader = uploader or upload_qa_image
    evaluator = evaluator or evaluate_photo
    structured = structured or structured_eval
    appender = appender or append_qa_row
    seeder = seeder or ensure_qa_user

    try:
        await asyncio.to_thread(seeder)
    except Exception:
        logger.exception("[VISUAL_QA] QA-user seed failed — evaluation may run against a missing profile")

    # Blind founder pre-verdict (CD #341e): text before the delimiter is the
    # utterance Eura hears; text after it never enters the coaching prompt.
    utterance, _, pre_verdict = (body or "").partition(PRE_VERDICT_DELIMITER)
    utterance = utterance.strip()
    pre_verdict = pre_verdict.strip()

    rows_written = 0
    now = datetime.datetime.now(datetime.timezone.utc)
    for index, (media_url, content_type) in enumerate(media, start=1):
        try:
            image = await downloader(media_url)
        except Exception:
            logger.exception(f"[VISUAL_QA] media download failed ({sender}, item {index}) — skipping")
            continue

        ext = "png" if "png" in (content_type or "") else "jpg"
        filename = f"{now.strftime('%Y-%m-%d_%H%M%S')}_{sender}_{index:03d}.{ext}"
        try:
            image_link = await asyncio.to_thread(uploader, image, filename, content_type or "image/jpeg")
        except Exception:
            logger.exception(f"[VISUAL_QA] image upload failed ({filename})")
            image_link = ""

        try:
            evaluation = await evaluator(image, utterance or DEFAULT_PROMPT)
        except Exception as e:
            logger.exception(f"[VISUAL_QA] evaluation failed ({filename})")
            evaluation = {
                "response": f"(pipeline error: {type(e).__name__}: {e})",
                "score": None,
                "vision_read": "",
                "intent": None,
                "knowledge_count": None,
            }

        fired = evaluation.get("knowledge_fired")
        count = evaluation.get("knowledge_count")
        if fired:
            knowledge_cell = ", ".join(fired)
        elif count:
            knowledge_cell = f"{count} entries"
        else:
            knowledge_cell = "none"
        if evaluation.get("intent"):
            knowledge_cell += f" (intent: {evaluation['intent']})"

        # Call 2 — independent structured read of the same image (no knowledge
        # context by design, CD #341b). Failure or a missing key degrades to blank
        # structured columns, never loses the row.
        eval2 = None
        try:
            eval2 = await structured(image, utterance or DEFAULT_PROMPT)
        except Exception:
            logger.exception(f"[VISUAL_QA] structured eval failed ({filename})")
        eval2 = eval2 or {}
        structured_cells = []
        for f in STRUCTURED_EVAL_FIELDS:
            value = eval2.get(f)
            if f == "taste_directions" and value:
                structured_cells.append(", ".join(value))
            elif f == "execution_score":
                structured_cells.append(value if value not in (None, "") else "")
            else:
                structured_cells.append(value or "")

        row = [
            # A-D intake
            now.isoformat(timespec="seconds"),
            sender,
            image_link,
            utterance,
            # E-H Call 1
            evaluation.get("score") if evaluation.get("score") is not None else "",
            evaluation.get("vision_read") or "",
            evaluation.get("response") or "",
            knowledge_cell,
            # I-R Call 2
            *structured_cells,
            # S-W founder review (Pre-Verdict recorded blind at send time)
            pre_verdict,
            "",  # Agree?
            "",  # What's Wrong
            "",  # Should Have Said
            "",  # Fix Destination
        ]
        # USER_ENTERED parses a leading "=" as a formula — an LLM answer or
        # utterance that happens to start with one must stay text.
        row = [f"'{cell}" if isinstance(cell, str) and cell.startswith("=") else cell for cell in row]
        try:
            await asyncio.to_thread(appender, row)
            rows_written += 1
        except Exception:
            logger.exception(
                f"[VISUAL_QA] Sheet append failed ({filename}) — evaluation lost, response was: {str(evaluation.get('response'))[:200]}"
            )

    logger.info(f"[VISUAL_QA] processed MMS from {sender}: {rows_written}/{len(media)} rows written")
    return rows_written
