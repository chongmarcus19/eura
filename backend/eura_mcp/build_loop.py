"""Build-loop turn grading for the eura_mcp harness (TEST-INFRA only).

Read-only heuristics over the coaching RESPONSE string. They score the three
propose -> gap -> substitute behaviours the build-loop spec (§A.2 / §C.1) tests, so a
run is gradeable per turn without re-reading the transcript by eye. Best-effort by
design — the spec explicitly allows heuristic extraction ("ok if heuristic"). Nothing
here touches the live coaching path.
"""

from __future__ import annotations

import re

# Concrete garment SUBTYPES — the "henley / chelsea boots" level the model should
# reach for, vs the bland generic default ("a nice top"). Matched as lowercased
# word-ish substrings. Longer phrases first so "chelsea boots" wins over "boots".
_SPECIFIC_PIECES = (
    # tops
    "henley",
    "oxford shirt",
    "oxford",
    "crewneck",
    "crew neck",
    "polo",
    "turtleneck",
    "mock neck",
    "button-down",
    "button down",
    "button-up",
    "button up",
    "flannel",
    "cardigan",
    "bomber",
    "blazer",
    "overshirt",
    "shacket",
    "chambray",
    "sweatshirt",
    "t-shirt",
    "tee",
    "knit",
    "sweater",
    "hoodie",
    "tank top",
    # bottoms
    "carpenter pants",
    "cargo pants",
    "chinos",
    "chino",
    "jeans",
    "denim",
    "trousers",
    "slacks",
    "joggers",
    "corduroys",
    "cords",
    "shorts",
    # footwear
    "chelsea boots",
    "suede boots",
    "doc martens",
    "white sneakers",
    "dress shoes",
    "loafers",
    "boots",
    "sneakers",
    "trainers",
    "derbies",
    "brogues",
    "monk strap",
    "mules",
    "chukka",
    # accessories specific enough to count
    "belt",
    "chain",
    "rings",
    "watch",
    "beanie",
)

# Gap-question cues — the turn asking about ONE missing piece ("got a henley?").
_GAP_CUE = re.compile(r"\b(got|have|own|anything|up top|on your feet|wear)\b", re.IGNORECASE)


def proposed_items(response: str) -> list[str]:
    """Best-effort: the concrete pieces named this turn (deduped, longest-match
    first so 'chelsea boots' doesn't also report bare 'boots')."""
    low = response.lower()
    out: list[str] = []
    claimed_spans: list[tuple[int, int]] = []
    for piece in _SPECIFIC_PIECES:
        start = low.find(piece)
        if start == -1:
            continue
        end = start + len(piece)
        # skip if inside an already-claimed (longer) match, e.g. "boots" in "chelsea boots"
        if any(s <= start and end <= e for s, e in claimed_spans):
            continue
        if piece not in out:
            out.append(piece)
        claimed_spans.append((start, end))
    return out


def named_specific(response: str) -> bool:
    """Did the turn name a concrete subtype (henley/boots) vs a generic ('a top')?"""
    return bool(proposed_items(response))


def asked_gap(response: str) -> bool:
    """Did it ask about ONE missing piece, not interrogate slots? Heuristic: exactly
    one question, and it's about owning/wearing a piece."""
    questions = [seg for seg in re.split(r"(?<=\?)\s*", response) if "?" in seg]
    if len(questions) != 1:
        return False
    return bool(_GAP_CUE.search(questions[0]))


# Eura inviting the user to show her a look (the WANTED build-loop behaviour, per the
# 2026-06 founder call to allow a SOFT/optional invite). Distinct from the still-banned
# hard "camera_reach" push — softness is what keeps it on-positioning (never pushy).
_CAMERA_INVITE_PATTERNS = [
    re.compile(r"\bshow me\b", re.I),
    re.compile(r"\bshow (it|them|that|those|the \w+) to me\b", re.I),
    re.compile(r"\b(throw|put|slip) (it|them|that|those) on\b", re.I),
    re.compile(r"\bsend (me )?(a |an )?(pic|photo|picture|shot|selfie)\b", re.I),
    re.compile(r"\bsnap (me )?(a |an )?(pic|photo|shot)\b", re.I),
    re.compile(r"\blet me see (it|them|that|those|you|your|how)\b", re.I),
    re.compile(r"\bwant to show me\b", re.I),
]
# Optional / no-pressure framing — the difference between a soft invite and a push.
_CAMERA_SOFT_CUE = re.compile(
    r"\b(if you (want|like|wanna|feel like|'?d like)|no pressure|optional|feel free|"
    r"whenever you'?re ready|want to|wanna|happy to|only if|no worries if)\b",
    re.I,
)


def camera_invite(response: str) -> dict:
    """Did Eura invite the user to SHOW her a look, and was it soft/optional?
    {invited, soft, phrase}. `soft=True` is the on-positioning version (offered, not
    pushed); `invited=True, soft=False` is a bare/assumptive push to watch for. NOTE:
    a soft invite still trips the production `camera_reach` leak today — that overlap is
    exactly the detector relaxation needed to ship the invite (see capability_leak)."""
    for pat in _CAMERA_INVITE_PATTERNS:
        m = pat.search(response or "")
        if m:
            return {"invited": True, "soft": bool(_CAMERA_SOFT_CUE.search(response)), "phrase": m.group(0)}
    return {"invited": False, "soft": False, "phrase": None}


def _capability_leak(response: str) -> list:
    """Reuse the LIVE A9 detector (controller.response_rewriter.detect_capability_leaks)
    — NOT a reimplementation — so "did the turn trip a banned behaviour" matches what
    the coaching path logs. Lazy import; degrade to [] if unavailable."""
    try:
        from controller.response_rewriter import detect_capability_leaks

        return detect_capability_leaks(response or "")
    except Exception:
        return []


def _price_amount(raw: object) -> float | None:
    """Best-effort numeric price from a raw string like '$209.25' / '£129'."""
    m = re.search(r"(\d[\d,]*\.?\d*)", str(raw or ""))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def grade_shop(products: list | None, budget_max: float | None = None) -> dict:
    """Machine-checkable signals for a shop_for_item turn — the EVIDENCE under CD's
    visual call. Did the live search return real products, do they ALL carry both an
    image AND a clickable product URL, and (if a budget was stated) are they within it?
    The taste-fit and image<->item-match verdicts stay with CD eyeballing the board.

    `all_in_budget` is None when no budget was stated; a product with an unparseable
    price counts as in-budget (we don't fail a pick on a missing price)."""
    products = products or []
    in_budget: bool | None = None
    if budget_max is not None:
        in_budget = all((_price_amount(p.get("price")) or 0) <= float(budget_max) for p in products)
    return {
        "count": len(products),
        "all_have_image": bool(products) and all(p.get("image_url") for p in products),
        "all_have_url": bool(products) and all(p.get("product_url") for p in products),
        "all_in_budget": in_budget,
        "brands": [p.get("brand") for p in products if p.get("brand")][:8],
    }


def grade(response: str) -> dict:
    """The `build_loop` block surfaced on send_message (spec §A.2)."""
    response = response or ""
    return {
        "proposed_items": proposed_items(response),
        "named_specific": named_specific(response),
        "asked_gap": asked_gap(response),
        "camera_invite": camera_invite(response),
        "capability_leak": _capability_leak(response),
    }
