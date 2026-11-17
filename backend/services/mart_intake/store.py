"""Turn a web form submission into rows: one submission, one mart per line-group.

EVERYTHING FROM THE BROWSER IS UNTRUSTED. The endpoint is public and needs no account,
so build_submission() re-checks every field the page already checked, with hard caps.
It raises IntakeError with a message the person can act on; the route turns that into a
422.

PHOTOS ARE STORED IN POSTGRES (migration 077), in the same transaction as the brief, so
a submission is all-or-nothing: there is no separate upload step that can half-fail.
(076 put them in S3; production has no S3 configured, and the founders chose to keep
everything in the one database. `upload_errors` stays in the table, always 0 now.)

PHOTOS ARE RE-ENCODED, NOT STORED AS SENT. normalize_photo() decodes, applies the EXIF
orientation, downsizes and writes a fresh JPEG. That strips EXIF (phone photos carry GPS)
and means nothing but a decodable image is ever stored.
"""

from __future__ import annotations

import io
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

MAX_LINES = 6
MAX_LABEL = 300
MAX_ANSWER = 160
MAX_QUESTION = 200
MAX_SIZES = 120
MAX_BOARDS = 5
MAX_PHOTOS = 6
MAX_PHOTO_BYTES = 8 * 1024 * 1024
MAX_PARSED_BYTES = 20_000
MAX_PRICE = 10_000
PHOTO_EDGE = 1600
_HOOKS = {"italy", "90s", "gym"}
_PLACEMENTS = {"page", "popup"}
_PINTEREST_HOST = re.compile(r"(^|\.)pinterest\.[a-z.]+$|^pin\.it$", re.IGNORECASE)


class IntakeError(ValueError):
    """A submission we won't store, with a reason the person can act on."""


@dataclass
class Line:
    label: str
    group: int
    clothing_category: str | None = None
    max_price_usd: int | None = None
    question: str | None = None
    answer: str | None = None


@dataclass
class Submission:
    email: str
    brief: str
    lines: list[Line]
    sizes: str | None = None
    boards: list[tuple[str, int | None]] = field(default_factory=list)
    photo_for: list[int | None] = field(default_factory=list)
    hook: str | None = None
    placement: str | None = None
    utm: dict[str, str] = field(default_factory=dict)
    parsed: Any = None
    # "Connect Pinterest": the link's state and the boards picked from it,
    # [(board_id, name, username, line)]. Their pins are read after save.
    pinterest_state: str | None = None
    picked_boards: list[tuple[str, str, str | None, int | None]] = field(default_factory=list)
    # Filled by save_submission: [(reference_id, board_id)] for the background pin fetch.
    picked_refs: list[tuple[str, str]] = field(default_factory=list)

    def mart_groups(self) -> list[list[int]]:
        """Line indexes per mart, in the order the person wrote them."""
        order: list[int] = []
        members: dict[int, list[int]] = {}
        for i, line in enumerate(self.lines):
            if line.group not in members:
                order.append(line.group)
                members[line.group] = []
            members[line.group].append(i)
        return [members[g] for g in order]


def _json_field(raw: str | None, name: str, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        raise IntakeError(f"{name} isn't valid.") from None


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise IntakeError("Something in the form isn't valid text.")
    value = " ".join(value.split())
    if len(value) > limit:
        raise IntakeError(f"That's too long (max {limit} characters).")
    return value or None


def _price(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise IntakeError("A price isn't a whole number.")
    value = int(value)
    if not 1 <= value <= MAX_PRICE:
        raise IntakeError(f"Prices must be between $1 and ${MAX_PRICE:,}.")
    return value


def normalize_board(url: Any) -> str:
    if not isinstance(url, str) or len(url) > 500:
        raise IntakeError("A Pinterest link isn't valid.")
    url = url.strip()
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"https://{url}"
    host = urlparse(url).hostname or ""
    if not _PINTEREST_HOST.search(host):
        raise IntakeError("Only public Pinterest board links are supported.")
    return url


def build_submission(
    *,
    email: str,
    brief: str,
    pieces: str,
    sizes: str | None = None,
    boards: str | None = None,
    references_for: str | None = None,
    photo_count: int = 0,
    hook: str | None = None,
    placement: str | None = None,
    utm: str | None = None,
    parsed: str | None = None,
    pinterest: str | None = None,
) -> Submission:
    """Validate the raw form fields. `email` is assumed already syntax-checked by the route."""
    raw_pieces = _json_field(pieces, "pieces", None)
    if not isinstance(raw_pieces, list) or not 1 <= len(raw_pieces) <= MAX_LINES:
        raise IntakeError(f"Add between 1 and {MAX_LINES} things you're shopping for.")
    lines: list[Line] = []
    for i, raw in enumerate(raw_pieces):
        if not isinstance(raw, dict):
            raise IntakeError("A line isn't valid.")
        label = _text(raw.get("label"), MAX_LABEL)
        if not label or len(label) < 2:
            raise IntakeError("Every line needs a few words.")
        group = raw.get("group", i)
        if isinstance(group, bool) or not isinstance(group, int) or not 0 <= group < MAX_LINES:
            group = i
        lines.append(
            Line(
                label=label,
                group=group,
                clothing_category=raw.get("clothing_category")
                if raw.get("clothing_category") in ("women", "men", "both")
                else None,
                max_price_usd=_price(raw.get("max_price_usd")),
                question=_text(raw.get("question"), MAX_QUESTION),
                answer=_text(raw.get("answer"), MAX_ANSWER),
            )
        )

    brief_text = (brief or "").strip()[:4000] or "\n".join(line.label for line in lines)

    raw_boards = _json_field(boards, "boards", [])
    if not isinstance(raw_boards, list) or len(raw_boards) > MAX_BOARDS:
        raise IntakeError(f"Up to {MAX_BOARDS} Pinterest boards.")
    board_list: list[tuple[str, int | None]] = []
    for raw in raw_boards:
        if not isinstance(raw, dict):
            raise IntakeError("A Pinterest link isn't valid.")
        board_list.append((normalize_board(raw.get("url")), _line_ref(raw.get("piece"), len(lines))))

    pinterest_state, picked = _picked_boards(pinterest, len(lines))
    if len(board_list) + len(picked) > MAX_BOARDS:
        raise IntakeError(f"Up to {MAX_BOARDS} Pinterest boards.")

    if photo_count > MAX_PHOTOS:
        raise IntakeError(f"Up to {MAX_PHOTOS} photos.")
    raw_for = _json_field(references_for, "references_for", [])
    if not isinstance(raw_for, list):
        raw_for = []
    # Tolerate a short/long list: anything unmatched is "match it for me".
    photo_for = [_line_ref(raw_for[i] if i < len(raw_for) else None, len(lines)) for i in range(photo_count)]

    raw_utm = _json_field(utm, "utm", {})
    utm_clean = {}
    if isinstance(raw_utm, dict):
        for k, v in list(raw_utm.items())[:10]:
            if isinstance(k, str) and k.startswith("utm_") and isinstance(v, str):
                utm_clean[k[:40]] = v[:200]

    parsed_value = None
    if parsed:
        if len(parsed) > MAX_PARSED_BYTES:
            raise IntakeError("That's too much detail in one go.")
        parsed_value = _json_field(parsed, "parsed", None)

    return Submission(
        email=email.strip().lower(),
        brief=brief_text,
        lines=lines,
        sizes=_text(sizes, MAX_SIZES),
        boards=board_list,
        photo_for=photo_for,
        hook=hook if hook in _HOOKS else None,
        placement=placement if placement in _PLACEMENTS else None,
        utm=utm_clean,
        parsed=parsed_value,
        pinterest_state=pinterest_state,
        picked_boards=picked,
    )


_BOARD_ID = re.compile(r"^[0-9]{1,30}$")
_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


def _picked_boards(raw: str | None, n_lines: int) -> tuple[str | None, list[tuple[str, str, str | None, int | None]]]:
    """{"state": str, "username": str, "boards": [{"id", "name", "piece"}]} from the form."""
    value = _json_field(raw, "pinterest", None) if raw else None
    if not isinstance(value, dict):
        return None, []
    state = value.get("state")
    boards = value.get("boards")
    if not isinstance(state, str) or not 10 <= len(state) <= 128 or not isinstance(boards, list) or not boards:
        return None, []
    username = value.get("username")
    username = username if isinstance(username, str) and _USERNAME.match(username) else None
    out: list[tuple[str, str, str | None, int | None]] = []
    seen: set[str] = set()
    for b in boards:
        if not isinstance(b, dict):
            raise IntakeError("A Pinterest board isn't valid.")
        board_id = str(b.get("id", ""))
        if not _BOARD_ID.match(board_id):
            raise IntakeError("A Pinterest board isn't valid.")
        if board_id in seen:
            continue
        seen.add(board_id)
        out.append(
            (board_id, _text(b.get("name"), 200) or "Pinterest board", username, _line_ref(b.get("piece"), n_lines))
        )
    return state, out


def _line_ref(value: Any, n_lines: int) -> int | None:
    """A reference's target line, or None for "match it for me"."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < n_lines:
        return None
    return value


def normalize_photo(data: bytes) -> bytes:
    """Decode, orient, downsize, re-encode as JPEG. Strips EXIF. IntakeError if not an image."""
    if not data or len(data) > MAX_PHOTO_BYTES:
        raise IntakeError("A photo is too large (max 8 MB).")
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail((PHOTO_EDGE, PHOTO_EDGE))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        # DecompressionBombError: a tiny file that decodes to a gigantic image. Not an
        # OSError, so without naming it here it would surface as a 500.
        raise IntakeError("One of the photos couldn't be read. Try a JPEG or PNG.") from None


def save_submission(sub: Submission, submission_id: str, photos: list[bytes]) -> list[dict[str, str]]:
    """Write everything, photos included, in one transaction. Returns [{id, name}] per mart.

    `photos` are normalize_photo() output, aligned with `sub.photo_for`.
    """
    from psycopg2 import Binary
    from psycopg2.extras import Json

    from services.storage.closet_db import ClosetDatabase

    groups = sub.mart_groups()
    db = ClosetDatabase()
    marts_out: list[dict[str, str]] = []
    line_to_mart: dict[int, str] = {}
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO mart_submissions
                (id, email, brief, sizes, parsed, hook, placement, utm)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                submission_id,
                sub.email,
                sub.brief,
                sub.sizes,
                Json(sub.parsed) if sub.parsed is not None else None,
                sub.hook,
                sub.placement,
                Json(sub.utm),
            ),
        )
        for members in groups:
            lines = [sub.lines[i] for i in members]
            name = " + ".join(line.label for line in lines)[:200]
            payload = [
                {
                    "label": line.label,
                    "clothing_category": line.clothing_category,
                    "max_price_usd": line.max_price_usd,
                    "question": line.question,
                    "answer": line.answer,
                }
                for line in lines
            ]
            cursor.execute(
                "INSERT INTO marts (submission_id, email, name, lines) VALUES (%s, %s, %s, %s) RETURNING id",
                (submission_id, sub.email, name, Json(payload)),
            )
            mart_id = str(cursor.fetchone()["id"])
            marts_out.append({"id": mart_id, "name": name})
            for i in members:
                line_to_mart[i] = mart_id

        # With one mart there's nothing to match: "not sure" references belong to it.
        # (The form only asks "which mart?" when there are several.)
        only = marts_out[0]["id"] if len(marts_out) == 1 else None

        def target(line: int | None) -> str | None:
            return line_to_mart.get(line) if line is not None else only

        for url, line in sub.boards:
            cursor.execute(
                "INSERT INTO mart_references (submission_id, mart_id, kind, url) VALUES (%s, %s, 'board', %s)",
                (submission_id, target(line), url),
            )
        for board_id, name, username, line in sub.picked_boards:
            cursor.execute(
                "INSERT INTO mart_references (submission_id, mart_id, kind, url, meta)"
                " VALUES (%s, %s, 'board', %s, %s) RETURNING id",
                (
                    submission_id,
                    target(line),
                    f"https://www.pinterest.com/{username}/" if username else "https://www.pinterest.com/",
                    Json({"source": "connected", "board_id": board_id, "name": name}),
                ),
            )
            sub.picked_refs.append((str(cursor.fetchone()["id"]), board_id))
        for data, line in zip(photos, sub.photo_for):
            cursor.execute(
                "INSERT INTO mart_references (submission_id, mart_id, kind, image_data, content_type)"
                " VALUES (%s, %s, 'photo', %s, 'image/jpeg')",
                (submission_id, target(line), Binary(data)),
            )
    return marts_out
