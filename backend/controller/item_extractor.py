"""Per-turn item extraction as a model call (board #14 → #16 → #18).

WHY THIS REPLACED A REGEX. Three independent live passes found seven defects in
`item_state`'s cue-position extractor, none of them visible to the packs. Sorted by
class: TWO were referent resolution, FOUR were vocabulary and tokenisation. That
second number is the argument — a hand-written garment noun list is a standing bet
that English clothing vocabulary and its idioms can be enumerated, every loss is
silent, and every loss drops the thing the user just said.

`gpt-4o-mini` got all four of the defect utterances right zero-shot, with the prompt
below and no examples. See `docs/plans/EURA_ITEM_EXTRACTION_SHAPE.md` and
`backend/probes/item_extraction_cost.py`.

WHAT THIS MODULE IS NOT. It does not reason. It reads ONE utterance into rows.
`render_recap`, `state_summary`, `needs_purchase`, the occasion registry and every
detector stay deterministic and unit-tested — arithmetic over state has no business
involving a model.

THREE GUARDS, because a model feeding a gate needs them:

  1. SCHEMA. Unparseable or wrong-shaped output is treated as EMPTY, never as a
     rejection of everything. A malformed extraction must not be able to empty a
     recap.
  2. GROUNDING. A row whose name carries no garment noun the deterministic
     vocabulary recognises is DROPPED, and the drop is counted. The model cannot
     invent a garment into his recap; that is the worst failure available here and
     it is cheap to close. This is `extract_item_phrases` doing the job it is
     genuinely good at.
  3. FALLBACK. On any failure the caller runs the deterministic extractor instead.
     Not hypothetical: this branch spent an afternoon watching the product degrade
     to a canned string when the API credit ran out.

THE FALSIFICATION CONDITION, stated before the first run: if guard 2 drops a
meaningful share of CORRECT extractions, the guard is wrong and the honest response
is to loosen it and accept invented garments as a real risk. `LAST_EXTRACTION` carries
the drop count so that number is reported rather than assumed small.
"""

from __future__ import annotations

import json
import logging

from controller.item_state import (
    ACCEPTED,
    NOT_OWNED,
    OWNED,
    REJECTED,
    SCOPE_DURABLE,
    SCOPE_OCCASION,
    UNCONSIDERED,
    UNKNOWN,
    ItemState,
    _phrase_key,
    extract_item_phrases,
)

logger = logging.getLogger(__name__)

MODEL = "gpt-4o-mini"

#: Deliberately short. Every line earns its place against a measured defect, and the
#: temptation to add examples is the temptation to re-create the vocabulary list in
#: prose — the model already knows what a flannel is, which is the entire point.
EXTRACTION_SYSTEM = """You read ONE message from a user talking to their stylist and record what they said about specific garments.

Return JSON only:
{"items":[{"name":str,"ownership":"owned|not_owned|unknown","stance":"accepted|rejected|unconsidered","scope":"occasion|durable|none","referent":str}]}

name       the garment as they said it, including colour/material/cut ("black chelsea boots", "carpenter pants"). Singular or plural as spoken.
ownership  owned = they say they have it. not_owned = they say they don't, or would need to buy it. unknown = not stated.
stance     accepted = they've chosen it or committed to wearing it. rejected = they've declined it. unconsidered = merely mentioned.
scope      for a rejection only: "occasion" if it's about this event ("not tonight"), "durable" if it's about them ("I don't wear those"), "none" if unclear. Never guess durable.
referent   what a pronoun resolved to, or "" if named directly.

RULES
- Record ONLY what the user said. Never infer, never complete an outfit, never add a garment they did not name.
- A question is not a verdict. "what about the boots?" is unconsidered.
- Owning something and declining it are INDEPENDENT. "I've got black Chelseas but I don't want them tonight" is owned + rejected + occasion.
- A negation binds to every item in its own clause. "no chain, no watch" is two rejections.
- Idioms are not garments: "playing dress up", "dress code", "suits you", "over top", "in the bag".
- If the message names no garment, return {"items":[]}."""

#: Last turn's extraction, for the diagnostics channel. Same present-vs-zero rule as
#: `LAST_REWRITE_CAPTURE`: `attempted` False means the call never ran, which is a
#: different finding from "it ran and found nothing".
LAST_EXTRACTION: dict = {
    "attempted": False,
    "ok": False,
    "rows": 0,
    "kept": 0,
    "dropped_ungrounded": 0,
    "dropped_names": [],
    "fell_back": False,
    "error": None,
}

_OWNERSHIP = {OWNED, NOT_OWNED, UNKNOWN}
_STANCE = {ACCEPTED, REJECTED, UNCONSIDERED}
_SCOPE = {SCOPE_OCCASION: SCOPE_OCCASION, SCOPE_DURABLE: SCOPE_DURABLE, "none": None, "": None}


def _reset() -> None:
    LAST_EXTRACTION.update(
        attempted=False,
        ok=False,
        rows=0,
        kept=0,
        dropped_ungrounded=0,
        dropped_names=[],
        fell_back=False,
        error=None,
    )


def extraction_snapshot() -> dict:
    """Read-only view of the last turn's extraction."""
    return dict(LAST_EXTRACTION)


def _grounded(name: str) -> bool:
    """Does `name` contain a garment noun the deterministic vocabulary recognises?

    GUARD 2. The model cannot put a garment into his recap that the utterance did not
    contain a word for. Deliberately checks the NAME rather than the utterance: a
    hallucinated row is hallucinated in its name, and checking against the utterance
    would re-introduce the tokenisation problems this module exists to leave behind.
    """
    return bool(extract_item_phrases(name or ""))


def validate(rows, *, turn: int, occasion: str | None) -> list[ItemState]:
    """Schema-check and ground `rows` into ItemState objects. Never raises.

    Guards 1 and 2. Anything that fails either is dropped, counted, and named —
    a silently discarded row is the same defect as a silently missed one.
    """
    out: list[ItemState] = []
    dropped: list[str] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        if not _grounded(name):
            dropped.append(name)
            continue
        key = _phrase_key(name)
        if not key:
            dropped.append(name)
            continue
        stance = row.get("stance")
        stance = stance if stance in _STANCE else UNCONSIDERED
        ownership = row.get("ownership")
        ownership = ownership if ownership in _OWNERSHIP else UNKNOWN
        scope = _SCOPE.get(str(row.get("scope") or "none"), None) if stance == REJECTED else None
        out.append(
            ItemState(
                name=name.lower(),
                key=key,
                ownership=ownership,
                stance=stance,
                occasion=occasion,
                rejection_scope=scope,
                first_turn=turn,
                last_turn=turn,
                raised_by="user",
                evidence=str(row.get("referent") or "")[:160],
            )
        )
    LAST_EXTRACTION["dropped_ungrounded"] = len(dropped)
    LAST_EXTRACTION["dropped_names"] = dropped[:6]
    LAST_EXTRACTION["kept"] = len(out)
    return out


async def extract_items(user_text: str, *, turn: int, occasion: str | None = None) -> list[ItemState] | None:
    """One utterance → validated item rows, or None if the caller should fall back.

    None and [] are DIFFERENT and the distinction is the whole failure contract:
    `[]` means the model read the turn and found no garment (a normal outcome on most
    turns); `None` means the call did not produce a usable answer, and the caller runs
    the deterministic extractor instead.
    """
    _reset()
    if not isinstance(user_text, str) or not user_text.strip():
        return []
    LAST_EXTRACTION["attempted"] = True
    try:
        from services.llm.openai_client import OpenAIClient

        result = await OpenAIClient().analyze_with_text_async(
            prompt=f"USER: {user_text}",
            system_message=EXTRACTION_SYSTEM,
            model=MODEL,
            max_tokens=400,
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        # `analyze_with_text_async` PARSES the JSON and returns the object itself
        # (plus `_finish_reason`) — it does not hand back a `response` string. Reading
        # for `response` returned "" on every call and the extractor silently reported
        # zero items on utterances it had actually read correctly: an empty result and
        # a broken reader look identical from the outside, which is the whole reason
        # `rows is None` and `rows == []` are kept distinct below.
        payload = result if isinstance(result, dict) else {}
        rows = payload.get("items")
        if rows is None and isinstance(payload.get("response"), str):
            rows = (json.loads(payload["response"]) or {}).get("items")
        if rows is None:
            raise ValueError(f"no `items` key in extraction payload (keys={list(payload)[:6]})")
        LAST_EXTRACTION["rows"] = len(rows) if isinstance(rows, list) else 0
        states = validate(rows, turn=turn, occasion=occasion)
        LAST_EXTRACTION["ok"] = True
        return states
    except Exception as e:
        # GUARD 3. Every failure lands here — API error, timeout, malformed JSON, a
        # schema the model drifted off. The caller falls back to the deterministic
        # extractor, which is why that code stays in the tree.
        LAST_EXTRACTION["error"] = f"{type(e).__name__}: {e}"[:200]
        LAST_EXTRACTION["fell_back"] = True
        logger.warning("[ITEM_EXTRACT] fell back to deterministic: %s", LAST_EXTRACTION["error"])
        return None


def merge(states: dict[str, ItemState], rows: list[ItemState], *, turn: int) -> list[str]:
    """Fold extracted rows into the session's item state. Returns the keys touched.

    The merge is deliberately conservative in one direction: an extraction never
    downgrades a stance to `unconsidered`. The model sees one utterance; the session
    remembers all of them, and a turn that merely mentions a piece he rejected three
    turns ago must not un-reject it. Ownership and a real stance DO overwrite — a
    later statement about the same garment is a correction, which is the case the
    `correction` pack exists for.
    """
    touched: list[str] = []
    for row in rows or []:
        existing = states.get(row.key)
        if existing is None:
            states[row.key] = row
            touched.append(row.key)
            continue
        if row.ownership != UNKNOWN:
            existing.ownership = row.ownership
        if row.stance != UNCONSIDERED:
            existing.stance = row.stance
            existing.rejection_scope = row.rejection_scope
        if len(row.name) > len(existing.name):
            existing.name = row.name
        existing.raised_by = "user"
        existing.last_turn = turn
        if row.evidence:
            existing.evidence = row.evidence
        touched.append(row.key)
    return touched
