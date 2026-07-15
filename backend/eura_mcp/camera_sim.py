"""Test-only camera SIMULATION for the build-loop harness.

Feeds a SCRIPTED on-body read into the real analyze/rate path with NO camera and NO
CV, so we can exercise Eura's invite -> see -> verdict loop and script good vs bad
reads. Mechanism (no edits to the CRITICAL rating/CV files):
  * monkeypatch the handler's `score_outfit_from_photo` to return a canned score_result
    built from the scripted read (this is the user's "read the file content instead of
    the frame" idea — the file content IS the analyze-outfit output);
  * provide a tiny valid stub frame so the rating handler's frame-gate passes and it
    takes the camera-OFF sequential path straight to the (patched) scorer.
Behavior-preserving when disabled.
"""

from __future__ import annotations

import base64

# 1x1 white PNG — a valid image so _compress_frame_for_vision (PIL) doesn't choke on
# the stub. The bytes are never actually scored (the patched scorer ignores them).
_STUB_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

_state = {"enabled": False, "read": None}


def stub_frame() -> bytes:
    return _STUB_PNG


def enable(read) -> None:
    """Arm the sim with a read: a free-text on-body description, OR a dict
    {score, reasoning, strengths, improvements} to script a good/bad verdict."""
    _state.update(enabled=True, read=read)


def disable() -> dict:
    _state.update(enabled=False, read=None)
    return {"enabled": False}


def _garment_tokens(name: str) -> set[str]:
    """Normalized, plural-folded token set for name-overlap matching. Base normalization reuses
    PROD's heard normalizer (services.memory.conversational_entry_service._normalize_heard_name) —
    the SAME one that stamped the seeded closet's names — so the two sides compare on equal terms;
    lazy-imported to keep this module hermetic at import. Plural fold: strip a trailing 's' on
    tokens >3 chars that don't end in 'ss' (loafers->loafer, jeans->jean; dress stays dress)."""
    from services.memory.conversational_entry_service import _normalize_heard_name

    tokens: set[str] = set()
    for tok in _normalize_heard_name(str(name)).split():
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        tokens.add(tok)
    return tokens


def _match_closet(items: list[str], owned: list[str] | None) -> tuple[list[str], bool]:
    """(closet_matches, cold_identified) by normalized name-overlap, the sim's stand-in for prod's
    embedding merge (closet_ingest: a seen garment that MERGES with an owned item -> closet_matches;
    anything INSERTED (new) -> cold_identified = inserted > 0).
      * owned is None  -> ([], False): no closet wired -> preserve the pre-Phase-3 defaults, so
        non-closet callers are unchanged.
      * owned == []    -> everything shown is new -> cold_identified = True (mirrors an empty closet
        inserting every garment).
    A garment matches an owned item when either normalized token set contains the other (owned
    "loafers" ⊆ shown "brown loafers"; shown "shirt" ⊆ owned "white shirt"). On a match we return
    the OWNED item's name (what prod appends: result.target.name — the piece Eura can name)."""
    if owned is None:
        return [], False
    owned_toks = [(name, _garment_tokens(name)) for name in owned if name]
    matches: list[str] = []
    cold = False
    for garment in items:
        gt = _garment_tokens(garment)
        hit = next((name for name, ot in owned_toks if ot and (ot <= gt or gt <= ot)), None)
        if hit is not None:
            matches.append(hit)
        else:
            cold = True
    return matches, cold


def cv_context_from_read(read, owned: list[str] | None = None) -> dict | None:
    """Derive a coaching `cv_context` from the SAME scripted read the rate-me scorer gets, so a
    build-loop turn's coaching is aware of what's on the body. This is the sim mirror of the prod
    decision to reuse ONE vision read for both the rate-me verdict and cv_context (Phase 1).

    Shape consumed by `_build_coaching_context`: {items, closet_matches, cold_identified} — `items`
    renders as the prompt's `cv_output` (what she sees on him now).

    Prod emits `items` as a PER-GARMENT list ("navy blazer", "white tee", ... — one element each,
    built by `worn.append(item.name)` per segmented garment in closet_ingest). To converge (Phase 2):
      * dict read -> honor an explicit `items`/`worn` list (the PREFERRED shape for new scenarios),
        else fall back to `reasoning`, and carry `closet_matches`/`cold_identified` if scripted.
      * free-text read -> COMMA-SPLIT into per-garment items ("navy blazer, white tee" ->
        ["navy blazer", "white tee"]). Heuristic: a pragmatic bridge, far closer to prod than the
        old one-blob `[read]`. It deliberately does NOT parse "over a"/"with"/"and" (an NLP rabbit
        hole) — pass an explicit `items` list when a read needs exact garment boundaries.

    `owned` (Phase 3): the user's closet item names. When provided, closet_matches / cold_identified
    are computed by name-overlap against it (see _match_closet), the way prod reconciles a seen
    garment against his closet — so "that navy blazer you showed me" and "something new" become real
    and testable. None = no closet wired -> the old defaults ([] / False). An explicit
    closet_matches/cold_identified on a DICT read still WINS (author override), so scripted scenarios
    are unchanged.

    Returns None for an empty read, so coaching stays unaware exactly as it is today."""
    if not read:
        return None
    if isinstance(read, dict):
        items = read.get("items") or read.get("worn")
        if not items and read.get("reasoning"):
            items = [read["reasoning"]]
        items = list(items or [])
        auto_matches, auto_cold = _match_closet(items, owned)
        return {
            "items": items,
            # Explicit script wins per-field; else the name-overlap result against `owned`.
            "closet_matches": list(read["closet_matches"]) if "closet_matches" in read else auto_matches,
            "cold_identified": bool(read["cold_identified"]) if "cold_identified" in read else auto_cold,
        }
    # Free-text fallback: comma-split into per-garment items (heuristic — see docstring).
    items = [g.strip() for g in str(read).split(",") if g.strip()] or [str(read)]
    matches, cold = _match_closet(items, owned)
    return {"items": items, "closet_matches": matches, "cold_identified": cold}


def _canned_result(read) -> dict:
    try:
        from methods.rating import _default_structured_fields

        base = _default_structured_fields()
    except Exception:
        base = {}
    if isinstance(read, dict):
        base.update(read)
        base.setdefault("score", 7)
        base.setdefault("reasoning", "")
        base.setdefault("strengths", [])
        base.setdefault("improvements", [])
    else:
        base.update(score=7, reasoning=str(read), strengths=[], improvements=[])
    return base


def install() -> bool:
    """Idempotently wrap the handler's score_outfit_from_photo so it returns the scripted
    read instead of running vision. Returns True if newly installed."""
    import controller.handlers.rating_handlers as rh

    if getattr(rh.score_outfit_from_photo, "_camera_sim_wrapped", False):
        return False
    orig = rh.score_outfit_from_photo

    async def wrapper(*args, **kwargs):
        if _state["enabled"]:
            return _canned_result(_state["read"])
        return await orig(*args, **kwargs)

    wrapper._camera_sim_wrapped = True
    rh.score_outfit_from_photo = wrapper
    return True
