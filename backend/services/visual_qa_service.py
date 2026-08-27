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

# How long to wait for the in-flight reasoner after the turn answers. ~19s typical, so this is
# generous enough for a slow run without hanging the MMS background task forever.
REASONER_JOIN_TIMEOUT_S = 90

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
    against its ordinary 15GB.

    SCOPES ARE DELIBERATELY UNSET, which is the whole reason this paragraph exists.
    These creds are not upload-only — reasoner/data_sources/visual_qa_read.py downloads
    photos on them too. Naming scopes here GRANTS nothing; it NARROWS: they go out as the
    `scope` param of the refresh grant and Google issues an access token limited to that
    list. So the hardcoded drive.file that used to sit here would have kept the read path
    blind to hand-uploaded photos even AFTER the token was re-minted with drive.readonly
    — the grant would be wide and every request would throw the width away. Unset means
    "whatever this refresh token was actually granted", so widening the mint widens the
    reads with no code change and no deploy ordering to get right. Same reason
    board_mcp/drive_images._client() names none.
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


# The sheet grades THE EURA PIPELINE. Every machine column comes from the real turn — the reasoner
# artifact the coaching was actually built from — and then the founder's blind judgment.
#
# WHAT WAS REMOVED, AND WHAT IT COST (founder call, 2026-08-03):
#   - "Score" / "Vision Read" came from score_outfit_from_photo, the PROD SCORER. That path is being
#     deleted, the fork produces no score on purpose (#394 §6 / #404: ~3 points of run-to-run
#     noise), and grading against it meant grading noise from the system being replaced.
#   - CALL 2, the independent gpt-4o structured eval, is gone entirely. It was a blind control whose
#     DISAGREEMENT with Eura was the signal — but Pre-Verdict is a better control: also blind, and
#     the actual taste authority. A generic model was never ground truth for taste.
#     THE COST, stated so it is not rediscovered: CD's #342 doctrine (taste never moves the verdict)
#     predicted Call 1 / Call 2 verdict CONVERGENCE with fix DIVERGENCE. That prediction now has no
#     instrument. Restoring it is ONE column — Call 2's verdict alone — not the ten that were here.
SHEET_COLUMNS = [
    # A-D intake
    "Date",
    "Sender",
    "Image",
    "Sender Note",
    # E-G the turn
    "Fork Narrated?",  # yes | not_ready | frame_mismatch | occasion_mismatch | malformed | fork_off
    "Eura's Take",
    "The Call",
    # H-S the five stages
    "Observation",
    "Read: Direction",
    "Read: What's Carrying It",
    "Read: Breaks",
    "Read: Mechanical Why",
    "Room: Occasion Fit",
    "Room: What Clashes",
    "Room: Bridge",
    "Taste: Alignment",
    "Taste: Recognition",
    "Taste: Fix",
    "Taste: Register",
    # T-U provenance
    "Knowledge Fired",
    "Models + Latency",
    # V-Z founder review (Pre-Verdict is recorded blind at send time — see the
    # PRE_VERDICT_DELIMITER split in process_inbound_mms)
    "Pre-Verdict",
    "Agree?",
    "What's Wrong",
    "Should Have Said",
    "Fix Destination",
]

# The twelve stage cells, in sheet order. Kept beside SHEET_COLUMNS on purpose: they are one
# contract in two halves, and a header list that drifts from the row builder silently mislabels
# every future row.
_ARTIFACT_CELL_COUNT = 12


def _artifact_cells(verdict: dict | None) -> list:
    """The reasoner artifact -> the twelve stage columns.

    A missing artifact is NOT an error: it means the fork did not narrate this turn, which the
    "Fork Narrated?" column already states. Blank stage cells beside a non-"yes" status is a
    coherent row — filling them from a run the coaching did not come from would recreate the exact
    confound this rewrite removes.
    """
    if not isinstance(verdict, dict):
        return [""] * _ARTIFACT_CELL_COUNT

    vb = verdict.get("verdict_block") or {}
    sb = verdict.get("situation_block") or {}
    fb = verdict.get("fit_block") or {}
    perc = verdict.get("perception") or {}

    garments = "; ".join(
        f"{g.get('role')}: {g.get('description')}" for g in (perc.get("garments") or []) if isinstance(g, dict)
    )
    breaks = "; ".join(
        f"[{b.get('severity')}] {b.get('mechanic')}: {b.get('what')}"
        for b in (vb.get("breaks") or [])
        if isinstance(b, dict)
    )
    fixes = " | ".join(
        str(f.get("fix")) + (f" (-> {f.get('taste_direction')})" if f.get("taste_direction") else "")
        for f in (fb.get("fixes") or [])
        if isinstance(f, dict)
    )
    return [
        garments,
        vb.get("direction_read") or "",
        vb.get("whats_carrying_it") or "",
        # an EMPTY break list is a first-class answer ("nothing significant is broken"), not a
        # missing value — blank here would read as "the stage did not run"
        breaks or "(none)",
        vb.get("mechanical_why") or "",
        sb.get("occasion_fit") or "",
        sb.get("what_clashes") or "",
        sb.get("bridge") or "",
        fb.get("direction_alignment") or "",
        fb.get("recognition") or "",
        fixes,
        fb.get("register") or "",
    ]


def _models_and_latency(verdict: dict | None) -> str:
    """Which model served each layer, and how long it took — per row, from the run itself.

    Recorded because the models move (Terra shipped on THE READ and THE TASTE this week) and a
    graded row is only interpretable against the models that produced it. A sheet full of reads
    with no record of what read them cannot be re-read later.
    """
    if not isinstance(verdict, dict):
        return ""
    runs = [r for r in (verdict.get("phase_runs") or []) if isinstance(r, dict)]
    if not runs:
        return ""
    parts = [f"{r.get('phase')}={r.get('model')} {int(r.get('latency_ms') or 0) / 1000:.1f}s" for r in runs]
    by_phase = {r.get("phase"): int(r.get("latency_ms") or 0) for r in runs}
    # THE READ runs BESIDE OBSERVATION and THE ROOM chains behind it, so wall clock is NOT the sum
    # of the four — see pipeline.run_ab. Summing would overstate every row.
    critical = max(by_phase.get("verdict", 0), by_phase.get("perception", 0) + by_phase.get("situation", 0))
    critical += by_phase.get("fit", 0)
    return " | ".join(parts) + f" || critical~{critical / 1000:.1f}s"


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
        range=f"{sheet_name}!A:Z",
        valueInputOption="USER_ENTERED",
        body={"values": [row]},
    ).execute()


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

    Returns {response, verdict, fork_ready, intent, knowledge_count, knowledge_fired}.
    `verdict` is the REASONER ARTIFACT THE COACHING WAS BUILT FROM, read off session state after
    the turn so it is the same object the narrator voiced — not a second pipeline run, which would
    grade a read the user never heard. knowledge_fired is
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
    # WAIT FOR THE REASONER BEFORE READING ITS VERDICT.
    #
    # The turn answers in ~6s; the reasoner takes ~19s. That is the two-beat design working as
    # intended on voice — fast read now, considered read on the user's next beat — but it means a
    # QA harness that reads state the instant the turn returns reads it ~13s too early and gets
    # nothing, every time. That is why this sheet has never carried a reasoner column: not a bug in
    # the pipeline, a harness reading the answer before it was written.
    #
    # The controller parks the in-flight run on _reasoner_run_task (rating_handlers ~865). Joining it
    # here is HARNESS-ONLY -- no product path waits, and nothing about the turn changes.
    task = getattr(controller, "_reasoner_run_task", None)
    if task is not None and not task.done():
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=REASONER_JOIN_TIMEOUT_S)
        except TimeoutError:
            # Not fatal: the row still lands, with fork_ready saying why the stages are blank. A lost
            # row is worse than an incomplete one -- the row IS the founder's visibility.
            logger.warning(
                f"[VISUAL_QA] reasoner still running after {REASONER_JOIN_TIMEOUT_S}s — stages will be blank"
            )
        except Exception:
            logger.exception("[VISUAL_QA] reasoner run failed; stages will be blank")

    verdict = None
    try:
        held = controller.state.get_verdict()
        if isinstance(held, dict):
            verdict = held
    except Exception:
        logger.debug("[VISUAL_QA] no verdict on session state", exc_info=True)

    # fork_ready was recorded DURING the turn, when the verdict did not exist yet. Re-ask now that
    # the run has landed, so the column reports whether the read is USABLE rather than whether it
    # happened to be ready 13 seconds early. Voice narration is a separate question (see below).
    fork_ready = metrics.get("fork_ready") or "unknown"
    if verdict and fork_ready == "not_ready":
        fork_ready = "ready_after_turn"

    return {
        "response": (result or {}).get("response", "") if isinstance(result, dict) else str(result),
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_entries"),
        "knowledge_fired": knowledge_fired,
        # WHICH BRAIN SPOKE. Without this a prod-narrated turn is indistinguishable from a fork one
        # (_narrate_from_fork_verdict returns {"data": None}, carrying no marker), and the sheet
        # would silently grade the old scorer while claiming to grade the reasoner.
        "fork_ready": fork_ready,
        "verdict": verdict,
    }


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

        verdict = evaluation.get("verdict")
        row = [
            # A-D intake
            now.isoformat(timespec="seconds"),
            sender,
            image_link,
            utterance,
            # E-G the turn
            evaluation.get("fork_ready") or "unknown",
            evaluation.get("response") or "",
            ((verdict or {}).get("derived") or {}).get("disposition") or "",
            # H-S the five stages, straight off the artifact the coaching was built from
            *_artifact_cells(verdict),
            # T-U provenance
            knowledge_cell,
            _models_and_latency(verdict),
            # V-Z founder review (Pre-Verdict recorded blind at send time)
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
