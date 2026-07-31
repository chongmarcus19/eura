#!/usr/bin/env python3
"""STRIP-AUDIT PROMPT CAPTURE (board #361) — capture, do NOT reconstruct.

CD needs the fully-assembled coaching prompt EXACTLY as passed to the model, from a live run on a
test_ user, to draft the line-level strip against reality (the source has a documented dual-location
trap: sections in eura_coaching_system.py _PROMPT_SECTIONS vs the ~20 tail/injection passes appended
in eura_persona.get_system_prompt). This harness drives two real MiraController turns and captures
the assembled string at the LLM call boundary — WITHOUT editing any coaching source. It only:
  - monkeypatches controller.eura_persona.get_system_prompt at RUNTIME (restored on exit) to record
    (handler, modality, coaching_context, final_prompt) for every coaching call, then
  - attributes every block of the captured string to its owner by INTROSPECTING the live modules
    (_PROMPT_SECTIONS, the eura_persona str constants, the fashion_reasoning templates), and
  - evaluates the _CONDITIONAL_SECTIONS predicates against the real captured context.

DUMP 1 = camera read (vision path engaged) — the strip surface.
DUMP 2 = general chat (no photo, no verdict) — what must survive the strip untouched.

This is PRINTING, not building. It touches no _PROMPT_SECTIONS, changes no prod route, and is
gated to nothing. Needs live OPENAI/ANTHROPIC/DB (a real turn runs).

Usage (from backend/):
  python -m scripts.reasoner_prompt_dump \
     --profile test_rm_rugged --frame data/clothing_images/grey_fit.jpg \
     --env ../Mira/backend/.env --out ../evals/reasoner/strip_audit
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
logging.getLogger("controller").setLevel(logging.ERROR)

SEP = "\n\n---\n\n"
SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"
# Literal tail headers that get_system_prompt appends as INLINE f-strings (not module constants), so
# introspection can't see them — attributed by their distinctive first line.
_INLINE_TAIL_HEADERS = {
    "RECENT CONVERSATION": "eura_persona.get_system_prompt inline (RECENT CONVERSATION — Fix 1)",
    "BACKOFF RULE:": "eura_persona.get_system_prompt inline (BACKOFF RULE — Fix 2)",
    "TEXT MODE DENSITY:": "eura_persona.get_system_prompt inline (TEXT MODE DENSITY — Fix 3, text only)",
    "BANNED FILLERS:": "eura_persona.get_system_prompt inline (BANNED FILLERS — Fix 13)",
}
_DYNAMIC_HEADERS = {
    "SESSION CONTEXT": "eura_coaching_system.build_coaching_prompt — SESSION CONTEXT (dynamic per-turn)",
    "RELEVANT STYLING KNOWLEDGE": "fashion_reasoning.FASHION_KNOWLEDGE_SECTION_TEMPLATE (selected knowledge)",
    "RELEVANT BRAND CONTEXT": "fashion_reasoning.BRAND_GRAPH_SECTION_TEMPLATE (detected brands)",
    "SOURCED CONTEXT": "fashion_reasoning.SOURCED_CONTEXT_SECTION_TEMPLATE (Tavily enrichment)",
    # Computed per-turn injections (not module constants — introspection can't see them):
    "GARMENT VOCABULARY FOR THIS USER": "eura_persona._lane_garment_vocab (Pass 5A, injected pre-'User said:')",
}


def _load_env(path: str) -> None:
    import os

    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


_BRACE_RE = re.compile(r"\{[^{}]*\}")


def _literal_key(text: str) -> str:
    """The LONGEST run of literal (non-{token}) text in a constant. Keying on this — not the text
    before the first brace — is what distinguishes templated siblings whose literal PREFIX is
    identical (e.g. the three _WEATHER_LAYER_16_1_* tiers all start 'WEATHER NOTE: It is {temp}°F.
    Include a ...'; their distinguishing words come AFTER the token). It also survives token
    substitution, so the key matches the rendered form."""
    return max((s.strip() for s in _BRACE_RE.split(text or "")), key=len, default="").strip()


def _build_owner_registry() -> list[tuple[str, str]]:
    """Introspect the LIVE modules for every known prompt fragment -> owner label, keyed by longest
    literal run. Sorted longest-first so the most specific (longest) match wins, and distinct owners
    are kept even when their keys coincide (near-identical sibling templates)."""
    import controller.eura_persona as ep
    import prompts.eura_coaching_system as ecs

    reg: list[tuple[str, str]] = []
    for key, text in ecs._PROMPT_SECTIONS.items():
        if isinstance(text, str) and text.strip():
            reg.append((_literal_key(text), f"_PROMPT_SECTIONS['{key}']"))
    for name, val in vars(ep).items():
        # Skip dunders (__cached__ is the .pyc path, a str) and sentinel markers — not prompt content.
        if name.startswith("__") or name.endswith("_SENTINEL"):
            continue
        if isinstance(val, str) and len(val.strip()) >= 25:
            reg.append((_literal_key(val), f"eura_persona.{name}"))

    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for frag, owner in sorted(reg, key=lambda t: len(t[0]), reverse=True):
        if len(frag) < 12:  # too short to be a reliable probe
            continue
        pair = (frag[:120], owner)
        if pair in seen:
            continue
        seen.add(pair)
        out.append((frag, owner))
    return out


def _attribute_block(block: str, registry: list[tuple[str, str]]) -> str:
    s = block.strip()
    if not s:
        return "(empty)"
    for header, owner in {**_DYNAMIC_HEADERS, **_INLINE_TAIL_HEADERS}.items():
        if s.startswith(header):
            return owner
    for frag, owner in registry:  # registry is longest-first -> most specific wins
        if frag and frag in s:
            return owner
    return "UNATTRIBUTED (dynamic / per-turn injection / inline literal)"


def _annotate(handler: str, modality: str, context: dict, prompt: str, registry) -> dict:
    import prompts.eura_coaching_system as ecs

    blocks = prompt.split(SEP)
    ordered = []
    for i, b in enumerate(blocks):
        head = b.strip().splitlines()[0][:70] if b.strip() else ""
        ordered.append({"idx": i, "owner": _attribute_block(b, registry), "chars": len(b), "head": head})

    # _CONDITIONAL_SECTIONS predicate table (evaluate the REAL lambdas against the REAL context).
    predicates = {}
    for name, fn in ecs._CONDITIONAL_SECTIONS.items():
        try:
            fired = bool(fn(context))
        except Exception as e:
            fired = f"ERROR: {type(e).__name__}: {e}"
        predicates[name] = fired

    # Presence scan: every registered owner — did its text land in THIS prompt? Absent = "in source
    # but did not render" (the set CD would waste the audit on).
    present, absent = [], []
    for frag, owner in registry:
        (present if frag and frag in prompt else absent).append(owner)
    present = sorted(set(present))
    absent = sorted(set(absent) - set(present))

    marker_at = prompt.find(SESSION_CONTEXT_MARKER)
    return {
        "handler": handler,
        "modality": modality,
        "primary_intent": context.get("_primary_intent"),
        "camera_active": context.get("camera_active"),
        "prior_substantive_turn": context.get("_prior_substantive_turn"),
        "total_chars": len(prompt),
        "cache_prefix_chars": marker_at if marker_at >= 0 else None,
        "volatile_tail_chars": (len(prompt) - marker_at) if marker_at >= 0 else None,
        "n_blocks": len(blocks),
        "ordered_blocks": ordered,
        "conditional_predicates": predicates,
        "owners_present": present,
        "owners_absent_in_source_not_rendered": absent,
    }


def _md_for(tag: str, ann: dict) -> str:
    lines = [f"## {tag}", ""]
    lines += [
        f"- handler: `{ann['handler']}`  modality: `{ann['modality']}`  primary_intent: "
        f"`{ann['primary_intent']}`  camera_active: `{ann['camera_active']}`",
        f"- total chars: **{ann['total_chars']}**  |  cached prefix: **{ann['cache_prefix_chars']}**  "
        f"|  volatile tail: **{ann['volatile_tail_chars']}**  |  blocks: {ann['n_blocks']}",
        "",
        "### Block order → owner (top-to-bottom, exactly as assembled)",
        "",
        "| # | owner | chars | first line |",
        "| - | ----- | ----- | ---------- |",
    ]
    for b in ann["ordered_blocks"]:
        head = b["head"].replace("|", "\\|")
        lines.append(f"| {b['idx']} | {b['owner']} | {b['chars']} | {head} |")
    lines += ["", "### _CONDITIONAL_SECTIONS predicates (fired vs not — the did-not list matters)", ""]
    for name, fired in ann["conditional_predicates"].items():
        lines.append(f"- `{name}`: **{fired}**")
    lines += ["", "### In source but DID NOT render (the set that would waste the audit)", ""]
    lines += [f"- {o}" for o in ann["owners_absent_in_source_not_rendered"]] or [
        "- (none — everything registered rendered)"
    ]
    lines += ["", "### Owners present (attributed to a named home)", ""]
    lines += [f"- {o}" for o in ann["owners_present"]]
    return "\n".join(lines) + "\n"


async def _drive(args: argparse.Namespace) -> None:
    from io import BytesIO

    from PIL import Image

    import controller.eura_persona as ep
    from controller.mira_controller import MiraController
    from services.storage.closet_db import ClosetDatabase

    # resolve test_ name -> uuid
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE name = %s", (args.profile,))
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"profile not found in DB: {args.profile}")
    user_id = str(row["user_id"])

    # frame bytes for the camera read
    img = Image.open(args.frame).convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    frame_bytes = buf.getvalue()

    # --- runtime capture wrap (restored in finally). Handlers do a local
    # `from controller.eura_persona import get_system_prompt` at call time, so patching the module
    # attribute is picked up. No source edited.
    orig = ep.get_system_prompt
    captures: list[dict] = []

    def _wrapped(handler, modality="text", user_context_block="", coaching_context=None):
        result = orig(handler, modality, user_context_block, coaching_context)
        if coaching_context and handler not in ("intent_classifier", "combiner"):
            captures.append(
                {"handler": handler, "modality": modality, "context": dict(coaching_context), "prompt": result}
            )
        return result

    ep.get_system_prompt = _wrapped
    try:
        # DUMP 1 — camera read
        c1 = MiraController(user_id=user_id, modality="voice")
        c1.init_fsm()
        c1.set_camera(True)
        c1.state.set_frame(frame_bytes)
        n_before = len(captures)
        await c1.process_user_request(args.camera_utterance, return_full_result=True)
        cam_caps = captures[n_before:]

        # DUMP 2 — general chat (camera off, no photo)
        c2 = MiraController(user_id=user_id, modality="voice")
        c2.init_fsm()
        c2.set_camera(False)
        n_before = len(captures)
        await c2.process_user_request(args.chat_utterance, return_full_result=True)
        chat_caps = captures[n_before:]
    finally:
        ep.get_system_prompt = orig

    registry = _build_owner_registry()

    def _pick(caps: list[dict]) -> dict | None:
        return max(caps, key=lambda c: len(c["prompt"])) if caps else None

    cam = _pick(cam_caps)
    chat = _pick(chat_caps)
    if not cam or not chat:
        raise SystemExit(
            f"did not capture both prompts (camera coaching calls={len(cam_caps)}, chat={len(chat_caps)}). "
            "The turn may not have routed through a coaching handler."
        )

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "dump1_camera_read.prompt.txt").write_text(cam["prompt"], encoding="utf-8")
    (outdir / "dump2_general_chat.prompt.txt").write_text(chat["prompt"], encoding="utf-8")

    ann1 = _annotate(cam["handler"], cam["modality"], cam["context"], cam["prompt"], registry)
    ann2 = _annotate(chat["handler"], chat["modality"], chat["context"], chat["prompt"], registry)

    md = [
        "# Strip-audit prompt capture (board #361)",
        "",
        f"Profile: `{args.profile}` ({user_id})  |  camera utterance: `{args.camera_utterance}`  |  "
        f"chat utterance: `{args.chat_utterance}`",
        "",
        "Captured live at the `get_system_prompt` boundary (the exact string passed to the coaching "
        "model), NOT reconstructed. Raw prompts: `dump1_camera_read.prompt.txt`, "
        "`dump2_general_chat.prompt.txt`. Owner attribution is by introspection of the live "
        "`_PROMPT_SECTIONS`, the `eura_persona` string constants, and the `fashion_reasoning` "
        "templates. Anything from the ~20 `eura_persona.get_system_prompt` passes appears here "
        "attributed to its named constant/inline literal — that is the dual-location surface the "
        "line-level strip has to reason about.",
        "",
        _md_for("DUMP 1 — CAMERA READ (strip surface)", ann1),
        "",
        _md_for("DUMP 2 — GENERAL CHAT (must survive the strip)", ann2),
        "",
        "## Intent-scoping diff (what camera-read has that general-chat does not)",
        "",
    ]
    only_cam = [o for o in ann1["owners_present"] if o not in set(ann2["owners_present"])]
    only_chat = [o for o in ann2["owners_present"] if o not in set(ann1["owners_present"])]
    md += ["**Present in camera-read, absent in general-chat:**", ""]
    md += [f"- {o}" for o in only_cam] or ["- (none)"]
    md += ["", "**Present in general-chat, absent in camera-read:**", ""]
    md += [f"- {o}" for o in only_chat] or ["- (none)"]
    md += [
        "",
        "> NOTE (dual-location trap, board #361): owners prefixed `_PROMPT_SECTIONS[...]` live in "
        "`prompts/eura_coaching_system.py` (Marcus's read-only file); owners prefixed "
        "`eura_persona.*` and the inline literals live in `controller/eura_persona.py` and are "
        "appended AFTER assembly. A line-level strip has to name a home in A/B/C for each, per "
        "surface, and must not delete a whole `_PROMPT_SECTIONS` section that also carries delivery "
        "rules the persona tails reinforce.",
        "",
    ]
    (outdir / "STRIP_AUDIT_ANNOTATION.md").write_text("\n".join(md), encoding="utf-8")

    print(
        f"DUMP 1 (camera): handler={ann1['handler']} intent={ann1['primary_intent']} "
        f"chars={ann1['total_chars']} blocks={ann1['n_blocks']} cached_prefix={ann1['cache_prefix_chars']}"
    )
    print(
        f"DUMP 2 (chat):   handler={ann2['handler']} intent={ann2['primary_intent']} "
        f"chars={ann2['total_chars']} blocks={ann2['n_blocks']} cached_prefix={ann2['cache_prefix_chars']}"
    )
    print(f"only-in-camera owners: {len(only_cam)}  |  only-in-chat owners: {len(only_chat)}")
    print(f"\nwrote -> {outdir}/STRIP_AUDIT_ANNOTATION.md (+ 2 raw prompt dumps)")


def main() -> int:
    p = argparse.ArgumentParser(description="Strip-audit prompt capture (board #361) — capture, not reconstruct.")
    p.add_argument("--profile", default="test_rm_rugged", help="seeded test_ profile name")
    p.add_argument("--frame", default="data/clothing_images/grey_fit.jpg", help="camera-read image")
    p.add_argument("--camera-utterance", default="how does this look")
    p.add_argument("--chat-utterance", default="hey, how's it going today?")
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default="../evals/reasoner/strip_audit")
    args = p.parse_args()

    _load_env(args.env)
    asyncio.run(_drive(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
