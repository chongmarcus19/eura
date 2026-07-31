#!/usr/bin/env python3
"""STRIP-AUDIT FOLLOW-UP CAPTURES (board #363). Capture, not reconstruct. Gate stands.

CD's #363 asked for two more captures after the #362 dumps:

CAPTURE 1 — the rating-path USER MESSAGE. The camera/Visual-QA path injects its coaching
instruction as a user message (rating_handlers._narrate_rating_coaching), OUTSIDE _PROMPT_SECTIONS,
in the strongest prompt position — and it does two jobs: "the single most important fix" (SELECTION
-> C) and "under 30-35 words" (DELIVERY -> stays). Plus a SIBLING SCAN: every per-turn user/assistant
instruction injected on a coaching path, named now (an unlisted one is how the audit ships with a hole).

CAPTURE 2 — one turn that fires the gated tails that are strip candidates: a cold scene + a work
occasion + a user pushing back. Targets: _WEATHER_LAYER_16_1_* / _LAYERING_ADD, _OCCUPATION_CALIBRATION,
_COLD_DISCOVERY, _OPINION_HOLD_22, _COVERAGE_GAP_HEDGE.

Both captured live at the real LLM boundary (PersonaClient.analyze_with_text_async) + the
get_system_prompt boundary, WITHOUT editing coaching source (runtime wrap, restored on exit).
Needs live OPENAI/ANTHROPIC/DB. Per CD: do NOT drive commerce; do NOT force the coaching-read handler.

Usage (from backend/):
  python -m scripts.reasoner_strip_capture2 --profile test_rm_rugged \
     --frame data/clothing_images/grey_fit.jpg \
     --env /abs/path/Mira/backend/.env --out ../evals/reasoner/strip_audit
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import inspect
import logging
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.reasoner_prompt_dump import _annotate, _build_owner_registry, _load_env

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
logging.getLogger("controller").setLevel(logging.ERROR)

# The gated tails CD named as strip candidates for Capture 2 (owner labels as attributed).
_CAPTURE2_TARGETS = [
    "eura_persona._WEATHER_LAYER_16_1_DEEP_COLD",
    "eura_persona._WEATHER_LAYER_16_1_COLD",
    "eura_persona._WEATHER_LAYER_16_1_MILD",
    "eura_persona._LAYERING_ADD",
    "eura_persona._OCCUPATION_CALIBRATION",
    "eura_persona._COLD_DISCOVERY",
    "eura_persona._OPINION_HOLD_22",
    "eura_persona._COVERAGE_GAP_HEDGE",
]


def _static_sibling_scan() -> list[str]:
    """Every analyze_with_text_async call site in the coaching handlers, mapped to its enclosing
    method — the full set of per-turn user-message injections (whether or not this run exercised
    them). Parsed from source so it can't drift from reality."""
    out: list[str] = []
    hdir = Path(__file__).resolve().parent.parent / "controller"
    files = [*(hdir / "handlers").glob("*.py"), hdir / "response_combiner.py"]
    for f in files:
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef))]
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "analyze_with_text_async"
            ):
                line = node.lineno
                owner = min(
                    (fn for fn in funcs if fn.lineno <= line <= (fn.end_lineno or line)),
                    key=lambda fn: line - fn.lineno,
                    default=None,
                )
                out.append(f"{f.name}:{line} — {owner.name if owner else '?'}")
    return sorted(out)


def _caller_site() -> str:
    for fr in inspect.stack()[2:]:
        fn = fr.filename.replace("\\", "/")
        if "/controller/" in fn and "persona_client" not in fn:
            return f"{Path(fn).name}:{fr.lineno} in {fr.function}"
    return "?"


async def _drive(args: argparse.Namespace) -> None:
    from PIL import Image

    import controller.eura_persona as ep
    import services.llm.persona_client as pc
    from controller.mira_controller import MiraController
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE name = %s", (args.profile,))
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"profile not found in DB: {args.profile}")
    user_id = str(row["user_id"])

    img = Image.open(args.frame).convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    frame_bytes = buf.getvalue()

    # --- runtime wraps (restored in finally): capture (system, user, site) at the LLM boundary and
    # (context, prompt) at the get_system_prompt boundary. No source edited.
    llm_calls: list[dict] = []
    sys_caps: list[dict] = []
    orig_llm = pc.PersonaClient.analyze_with_text_async
    orig_gsp = ep.get_system_prompt

    async def _wrap_llm(self, *a, **k):
        prompt = k.get("prompt", a[0] if a else "")
        llm_calls.append(
            {
                "system": k.get("system_message", ""),
                "user": prompt,
                "max_tokens": k.get("max_tokens"),
                "temperature": k.get("temperature"),
                "site": _caller_site(),
                "task": getattr(self, "task", None),
            }
        )
        return await orig_llm(self, *a, **k)

    def _wrap_gsp(handler, modality="text", user_context_block="", coaching_context=None):
        result = orig_gsp(handler, modality, user_context_block, coaching_context)
        if coaching_context and handler not in ("intent_classifier", "combiner"):
            sys_caps.append(
                {"handler": handler, "modality": modality, "context": dict(coaching_context), "prompt": result}
            )
        return result

    pc.PersonaClient.analyze_with_text_async = _wrap_llm
    ep.get_system_prompt = _wrap_gsp
    try:
        # ---- CAPTURE 1: two rating-path user-message injections.
        # (a) camera + "how does this look" (occasion unknown) -> _ask_rating_occasion_gate (Case A).
        # (b) voice + frame + KNOWN occasion -> the sequential scored read -> _narrate_rating_coaching,
        #     which is the fix-SELECTION user message CD named. (Camera mode does a warm partial read +
        #     background scoring instead; the fix-selection injection is on the sequential scored path.)
        n = len(llm_calls)
        c1a = MiraController(user_id=user_id, modality="voice")
        c1a.init_fsm()
        c1a.set_camera(True)
        c1a.state.set_frame(frame_bytes)
        await c1a.process_user_request("how does this look", return_full_result=True)  # -> occasion gate

        c1b = MiraController(user_id=user_id, modality="voice")
        c1b.init_fsm()
        c1b.set_camera(False)
        c1b.state.set_frame(frame_bytes)
        if c1b.fsm:
            c1b.fsm.occasion = "a wedding tonight"  # occasion KNOWN -> scored read, not the gate
        await c1b.process_user_request("rate my outfit", return_full_result=True)  # -> _narrate_rating_coaching
        cap1_calls = llm_calls[n:]

        # ---- CAPTURE 2: cold + work occasion + pushback. The targets SPLIT BY TURN POSITION —
        # _WEATHER_LAYER_16_1 is T1-only (first substantive turn), while _OPINION_HOLD_22 needs a prior
        # Eura suggestion + pushback (T2). So capture BOTH turns and merge fired targets.
        c2 = MiraController(user_id=user_id, modality="voice")
        c2.init_fsm()
        c2.set_camera(False)
        c2.state.context["weather"] = "35°F and windy"  # fires _WEATHER_LAYER_16_1 (deep cold < 45)
        if c2.fsm:
            c2.fsm.occasion = "a day on the job site"  # work occasion -> _OCCUPATION_CALIBRATION
        n = len(sys_caps)
        await c2.process_user_request(
            "build me an outfit for a day on the job site, it's freezing out", return_full_result=True
        )
        cap2_t1 = sys_caps[n:]
        # re-seed (a turn can reset occasion/weather); then the pushback turn (T2 -> _OPINION_HOLD_22)
        c2.state.context["weather"] = "35°F and windy"
        if c2.fsm:
            c2.fsm.occasion = "a day on the job site"
        n = len(sys_caps)
        await c2.process_user_request("nah, I don't like that, not feeling it at all", return_full_result=True)
        cap2_t2 = sys_caps[n:]
    finally:
        pc.PersonaClient.analyze_with_text_async = orig_llm
        ep.get_system_prompt = orig_gsp

    registry = _build_owner_registry()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    # ---- CAPTURE 1 output: the rating-path user message(s)
    fix_call = next((c for c in cap1_calls if "most important fix" in (c["user"] or "")), None)
    if fix_call is None:  # occasion may have re-gated; fall back to the largest rating user msg
        fix_call = max(cap1_calls, key=lambda c: len(c["user"] or ""), default=None)
    cap1_txt = []
    if fix_call:
        (outdir / "capture1_rating_user_message.txt").write_text(fix_call["user"], encoding="utf-8")
        cap1_txt = [
            "## CAPTURE 1 — rating-path USER MESSAGE (outside _PROMPT_SECTIONS, strongest position)",
            "",
            f"- call site: `{fix_call['site']}`  |  client task: `{fix_call['task']}`  |  "
            f"max_tokens={fix_call['max_tokens']} temp={fix_call['temperature']}",
            f"- raw user message: `capture1_rating_user_message.txt` ({len(fix_call['user'])} chars)",
            "",
            "SELECTION vs DELIVERY inside this one message (line-level, per #357/#363):",
        ]
        for ln in (fix_call["user"] or "").splitlines():
            s = ln.strip()
            if not s:
                continue
            tag = ""
            low = s.lower()
            if "most important fix" in low or "what's working" in low or "verdict" in low:
                tag = "  <= SELECTION (migrates to C)"
            elif "word" in low and ("under" in low or "sentence" in low or "max" in low):
                tag = "  <= DELIVERY (tuned, stays; rewritten to voice the handed fix at same budget)"
            cap1_txt.append(f"    {s[:150]}{tag}")
        cap1_txt.append("")
    else:
        cap1_txt = ["## CAPTURE 1 — NOT CAPTURED (turn did not reach _narrate_rating_coaching)", ""]

    # ---- SIBLING SCAN
    runtime_sites = sorted({f"{c['site']}  (task={c['task']})" for c in llm_calls if c["site"] != "?"})
    static_sites = _static_sibling_scan()

    # ---- CAPTURE 2 output: gated-tails across BOTH turns (targets split by turn position)
    def _pick(caps):
        return max(caps, key=lambda c: len(c["prompt"]), default=None)

    t1, t2 = _pick(cap2_t1), _pick(cap2_t2)
    cap2_txt = ["## CAPTURE 2 — gated tails (cold + work occasion + pushback)", ""]
    present_any: set[str] = set()
    for tag, turn, label in (("T1", t1, "cold opening (first substantive turn)"), ("T2", t2, "pushback turn")):
        if not turn:
            cap2_txt += [f"### {tag} — NOT CAPTURED", ""]
            continue
        fname = f"capture2_{tag.lower()}.prompt.txt"
        (outdir / fname).write_text(turn["prompt"], encoding="utf-8")
        ann = _annotate(turn["handler"], turn["modality"], turn["context"], turn["prompt"], registry)
        present = set(ann["owners_present"])
        present_any |= present
        cap2_txt += [
            f"### {tag} — {label}",
            "",
            f"- handler: `{ann['handler']}`  intent: `{ann['primary_intent']}`  chars: {ann['total_chars']}  "
            f"(raw: `{fname}`)",
            "- target tails this turn: "
            + ", ".join(f"{t.split('.')[-1]}={'FIRED' if t in present else 'no'}" for t in _CAPTURE2_TARGETS),
            "- weather predicate inputs: "
            f"weather={turn['context'].get('weather')!r} occasion={turn['context'].get('occasion')!r} "
            f"prior_substantive_turn={turn['context'].get('_prior_substantive_turn')} "
            f"wardrobe_n={len(turn['context'].get('wardrobe_knowledge') or [])}",
            "",
        ]
    cap2_txt += ["### Target tails fired across BOTH turns (merged)", ""]
    for t in _CAPTURE2_TARGETS:
        cap2_txt.append(f"- {t}: **{'FIRED' if t in present_any else 'did not fire this run'}**")
    cap2_txt += [""]

    md = [
        "# Strip-audit follow-up captures (board #363)",
        "",
        f"Profile `{args.profile}` ({user_id}). Captured live at PersonaClient.analyze_with_text_async "
        "and get_system_prompt; no coaching source edited.",
        "",
    ]
    md += cap1_txt
    md += [
        "## SIBLING SCAN — per-turn user-message injections on coaching paths",
        "",
        "**Exercised this run (real call sites, from the stack):**",
        "",
    ]
    md += [f"- {s}" for s in runtime_sites] or ["- (none)"]
    md += [
        "",
        "**All analyze_with_text_async sites in the coaching handlers (static, source-parsed) — "
        "each is a per-turn user message that outranks the system sections when it fires:**",
        "",
    ]
    md += [f"- {s}" for s in static_sites]
    md += [""]
    md += cap2_txt
    md += [""]
    (outdir / "STRIP_AUDIT_CAPTURE2.md").write_text("\n".join(md), encoding="utf-8")

    is_fix = fix_call and "most important fix" in (fix_call["user"] or "")
    print(
        f"CAPTURE 1: {'FIX-SELECTION msg' if is_fix else 'fallback msg'} @ {fix_call['site'] if fix_call else 'MISSED'}"
    )
    print(f"SIBLINGS: {len(runtime_sites)} exercised, {len(static_sites)} total static sites")
    print(f"CAPTURE 2: fired_targets={[t.split('.')[-1] for t in _CAPTURE2_TARGETS if t in present_any]}")
    print(f"\nwrote -> {outdir}/STRIP_AUDIT_CAPTURE2.md (+ raw dumps)")


def main() -> int:
    p = argparse.ArgumentParser(description="Strip-audit follow-up captures (board #363).")
    p.add_argument("--profile", default="test_rm_rugged")
    p.add_argument("--frame", default="data/clothing_images/grey_fit.jpg")
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default="../evals/reasoner/strip_audit")
    args = p.parse_args()

    _load_env(args.env)
    asyncio.run(_drive(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
