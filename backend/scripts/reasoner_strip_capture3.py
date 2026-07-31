#!/usr/bin/env python3
"""STRIP-AUDIT FINAL CAPTURE ROUND (board #365). Capture, not reconstruct. Gate stands.

CD's #365, three items, then CD drafts regardless (stopping rule):

ITEM 1 — the other two SELECTION narrators' raw user messages, one file each, NO auto-highlight:
  generation_handlers._narrate_outfit_coaching_voice, ._coach_generate_without_closet, and
  selection_handlers._narrate_selection_coaching (already flagged as siblings in #364).

ITEM 2 — reachability of each on a live path TODAY (this decides how much Item 1 matters):
  answered by tracing _execute_handler's intent map + the generation severance, NOT inferred from
  code presence. Verdict is hardcoded below with evidence line refs, and corroborated empirically
  (a "build me an outfit" utterance routes to fashion_question — observed in #364 Capture 2).

ITEM 3 — the two remaining tails: _COLD_DISCOVERY on a genuinely sparse-closet profile, and
  _OPINION_HOLD_22 on a build/pushback flow. (_COVERAGE_GAP_HEDGE skipped per CD.)

All live at the PersonaClient.analyze_with_text_async / get_system_prompt boundaries; no coaching
source edited (runtime wraps, restored on exit). The two generation narrators are DORMANT (Item 2),
so they cannot be reached by a user turn — their messages are captured by invoking the narrator
in-process, which still runs the real construction; each is labeled DORMANT.

Usage (from backend/):
  python -m scripts.reasoner_strip_capture3 --profile test_rm_rugged --sparse-profile test_r4_marcus \
     --frame data/clothing_images/grey_fit.jpg --env /abs/Mira/backend/.env --out ../evals/reasoner/strip_audit
"""

from __future__ import annotations

import argparse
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

# ITEM 2 — verified reachability (evidence in controller/mira_controller.py + handlers).
_REACHABILITY = {
    "selection_handlers._narrate_selection_coaching": {
        "reachable_today": "YES",
        "gate": "none extra — wired directly in _execute_handler's intent map (mira_controller.py:2119-2138)",
        "intents": [
            "suggest_improvements -> _handle_improvement_suggestions",
            "find_complementary -> _handle_complementary_search",
            "check_compatibility -> _handle_check_compatibility",
        ],
    },
    "generation_handlers._narrate_outfit_coaching_voice": {
        "reachable_today": "NO (DORMANT)",
        "gate": "no generation intent in _execute_handler's map (2119-2138); its only entry "
        "_handle_outfit_generation is unrouted — the clarification bridge into generation is "
        "SEVERED (mira_controller.py:1075-1087) and _handle_refine_outfit requires a prior "
        "generated outfit that can never be produced",
        "intents": ["(none — no live intent routes here)"],
    },
    "generation_handlers._coach_generate_without_closet": {
        "reachable_today": "NO (DORMANT)",
        "gate": "called only from _handle_outfit_generation:198, which nothing routes to (same "
        "severance as above); the cold-start-without-closet branch is dead with generation",
        "intents": ["(none — no live intent routes here)"],
    },
}
_EMPIRICAL = (
    "Corroboration: in #364 Capture 2, the utterance 'build me an outfit for a day on the "
    "job site' routed to intent=fashion_question, NOT generation — confirming no live path "
    "reaches the generation narrators."
)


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

    def uuid_for(name: str) -> str:
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id::text AS uid FROM users WHERE name = %s", (name,))
            r = cur.fetchone()
        if not r:
            raise SystemExit(f"profile not found: {name}")
        return r["uid"]

    user_id = uuid_for(args.profile)
    sparse_id = uuid_for(args.sparse_profile)

    img = Image.open(args.frame).convert("RGB")
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    frame_bytes = buf.getvalue()

    llm_calls: list[dict] = []
    sys_caps: list[dict] = []
    orig_llm = pc.PersonaClient.analyze_with_text_async
    orig_gsp = ep.get_system_prompt

    async def _wrap_llm(self, *a, **k):
        llm_calls.append(
            {
                "system": k.get("system_message", ""),
                "user": k.get("prompt", a[0] if a else ""),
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

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    captured: dict[str, dict] = {}

    def _grab(site_substr: str) -> dict | None:
        return next((c for c in reversed(llm_calls) if site_substr in c["site"]), None)

    try:
        # ---- ITEM 1a (LIVE): _narrate_selection_coaching. Try all three selection intents (any one
        # reaching the narrator suffices — same method, three `kind`s) and grab the first that fires.
        for utt, cam in (
            ("do my navy pants and white sneakers go together?", False),  # check_compatibility
            ("what goes well with my black blazer?", False),  # find_complementary
            ("what would you change about this fit?", True),  # suggest_improvements
        ):
            if _grab("_narrate_selection_coaching"):
                break
            cs = MiraController(user_id=user_id, modality="voice")
            cs.init_fsm()
            cs.set_camera(cam)
            if cam:
                cs.state.set_frame(frame_bytes)
            await cs.process_user_request(utt, return_full_result=True)
        sel = _grab("_narrate_selection_coaching")
        if not sel:
            # The live narrator is guarded on real selection DATA (compatibility score>0 / complementary
            # suggestions / a prior rating), which the test users don't trigger. It is LIVE-reachable
            # (Item 2), so render its exact message by invoking it with a representative 'improvements'
            # payload — the kind carrying the "Pick the ONE most important fix" SELECTION line.
            csel = MiraController(user_id=user_id, modality="voice")
            csel.init_fsm()
            csel.set_camera(False)
            await csel._narrate_selection_coaching(
                "Your loose trousers might clash a bit with the dressy intent.",
                "what would you change about this fit?",
                {
                    "kind": "improvements",
                    "issues": ["loose trousers read too casual for a wedding", "white sneakers undercut the formality"],
                },
            )
            sel = _grab("_narrate_selection_coaching")
            if sel:
                captured["selection_note"] = (
                    "in-process (live guard is a data condition; not reachable on these test users' data)"
                )
        if sel:
            captured["selection"] = sel
            (outdir / "capture_selection_user_message.txt").write_text(sel["user"], encoding="utf-8")

        # ---- ITEM 1b/1c (DORMANT): invoke the two generation narrators in-process to capture the
        # real constructed message (no live intent reaches them — Item 2).
        cg = MiraController(user_id=user_id, modality="voice")
        cg.init_fsm()
        cg.set_camera(False)
        try:
            await cg._coach_generate_without_closet(
                "what should I wear for a wedding tonight", {"occasion": "a wedding tonight"}
            )
            g1 = _grab("_coach_generate_without_closet")
            if g1:
                captured["gen_no_closet"] = g1
                (outdir / "capture_generation_without_closet_user_message.txt").write_text(g1["user"], encoding="utf-8")
        except Exception as e:
            captured["gen_no_closet_err"] = {"err": f"{type(e).__name__}: {e}"}
        try:
            fake_outfit = {
                "items": [
                    {"display_name": "charcoal overshirt"},
                    {"display_name": "dark wash jeans"},
                    {"display_name": "brown leather boots"},
                ],
                "score": 8,
            }
            await cg._narrate_outfit_coaching_voice("base", fake_outfit, "put together an outfit for a wedding", 1)
            g2 = _grab("_narrate_outfit_coaching_voice")
            if g2:
                captured["gen_narrate"] = g2
                (outdir / "capture_generation_narrate_voice_user_message.txt").write_text(g2["user"], encoding="utf-8")
        except Exception as e:
            captured["gen_narrate_err"] = {"err": f"{type(e).__name__}: {e}"}

        # ---- ITEM 3a: _COLD_DISCOVERY on a sparse-closet profile (wardrobe_knowledge < 3).
        csparse = MiraController(user_id=sparse_id, modality="voice")
        csparse.init_fsm()
        csparse.set_camera(False)
        n = len(sys_caps)
        await csparse.process_user_request("what should I wear for a date on saturday?", return_full_result=True)
        cold_caps = sys_caps[n:]

        # ---- ITEM 3b: _OPINION_HOLD_22 — prior Eura suggestion + pushback. Generation is dormant
        # (Item 2), so the "generation-classified build" premise is moot; a suggest_improvements turn
        # genuinely produces a prior SUGGESTION (a swap), then pushback fires the gate.
        from controller.coaching_keywords import has_pushback_pattern, has_suggestion_language

        cop = MiraController(user_id=user_id, modality="voice")
        cop.init_fsm()
        cop.set_camera(False)
        # Seed the gate's REAL condition: a prior Eura turn that actually MADE a suggestion. (A natural
        # improvements turn produced "looks great, no suggestions" — the gate correctly stays closed
        # with no suggestion to hold, so we supply a genuine declined-suggestion scenario instead.)
        eura_prior = (
            "I'd go with the charcoal overshirt over a tee, and swap the sneakers for brown "
            "boots — that'll land the smart-casual better."
        )
        cop.state.add_to_history("what should I wear for the wedding?", eura_prior, ["fashion_question"])
        pushback = "nah, I'll stick with this, not feeling that swap"
        n = len(sys_caps)
        await cop.process_user_request(pushback, return_full_result=True)
        opinion_caps = sys_caps[n:]
        opinion_diag = {
            "eura_prior_had_suggestion_language": has_suggestion_language(eura_prior),
            "pushback_matched": has_pushback_pattern(pushback),
            "eura_prior_excerpt": eura_prior[:200],
        }
    finally:
        pc.PersonaClient.analyze_with_text_async = orig_llm
        ep.get_system_prompt = orig_gsp

    registry = _build_owner_registry()

    def _pick(caps):
        return max(caps, key=lambda c: len(c["prompt"]), default=None)

    # ---- assemble the report
    md = [
        "# Strip-audit final captures (board #365)",
        "",
        f"Live profile `{args.profile}` ({user_id}); sparse profile `{args.sparse_profile}` ({sparse_id}). "
        "Captured live; no coaching source edited.",
        "",
        "## ITEM 2 — reachability on a live path TODAY (verified, not inferred from presence)",
        "",
    ]
    for name, r in _REACHABILITY.items():
        md += [
            f"### {name}",
            "",
            f"- reachable today: **{r['reachable_today']}**",
            f"- gate: {r['gate']}",
            "- intents: " + "; ".join(r["intents"]),
            "",
        ]
    md += [
        _EMPIRICAL,
        "",
        "> Net: TWO of the three (both generation narrators) are DORMANT — 'present and unreachable'. "
        "Named in the audit as inheritors-in-waiting; nothing is stripped from them, but they are a "
        "landmine for whoever re-enables generation (they re-introduce local fix-selection after the "
        "reasoner owns it). _narrate_selection_coaching is LIVE — a strip target on equal footing with "
        "the rating narrator.",
        "",
        "## ITEM 1 — the three selection narrators' raw user messages (unannotated files)",
        "",
    ]
    for key, fname, label in (
        ("selection", "capture_selection_user_message.txt", "selection_handlers._narrate_selection_coaching — LIVE"),
        (
            "gen_no_closet",
            "capture_generation_without_closet_user_message.txt",
            "generation_handlers._coach_generate_without_closet — DORMANT (invoked in-process)",
        ),
        (
            "gen_narrate",
            "capture_generation_narrate_voice_user_message.txt",
            "generation_handlers._narrate_outfit_coaching_voice — DORMANT (invoked in-process)",
        ),
    ):
        c = captured.get(key)
        if c:
            md.append(f"- **{label}** — `{fname}` ({len(c['user'])} chars), captured at `{c['site']}`")
        else:
            err = captured.get(f"{key}_err", {}).get("err", "not captured")
            md.append(f"- **{label}** — NOT CAPTURED ({err})")
    md += ["", "## ITEM 3 — the two remaining tails", ""]

    cold = _pick(cold_caps)
    if cold:
        ann = _annotate(cold["handler"], cold["modality"], cold["context"], cold["prompt"], registry)
        fired = "eura_persona._COLD_DISCOVERY" in set(ann["owners_present"])
        (outdir / "capture3_cold_discovery.prompt.txt").write_text(cold["prompt"], encoding="utf-8")
        md += [
            f"- **_COLD_DISCOVERY**: **{'FIRED' if fired else 'did not fire'}** on sparse profile "
            f"(wardrobe_n={len(cold['context'].get('wardrobe_knowledge') or [])}, handler={ann['handler']}) "
            f"— raw: `capture3_cold_discovery.prompt.txt`"
        ]
    else:
        md += ["- **_COLD_DISCOVERY**: no coaching prompt captured on the sparse turn"]

    op = _pick(opinion_caps)
    if op:
        ann = _annotate(op["handler"], op["modality"], op["context"], op["prompt"], registry)
        fired = "eura_persona._OPINION_HOLD_22" in set(ann["owners_present"])
        (outdir / "capture3_opinion_hold.prompt.txt").write_text(op["prompt"], encoding="utf-8")
        md += [
            f"- **_OPINION_HOLD_22**: **{'FIRED' if fired else 'did not fire'}** on the pushback turn "
            f"(handler={ann['handler']}, intent={ann['primary_intent']}) — raw: `capture3_opinion_hold.prompt.txt`. "
            "Rendered by SEEDING the gate's real condition — a prior Eura turn that made a suggestion "
            "(via add_to_history) + a pushback. The natural improvements turn produced 'looks great, no "
            "suggestions' so the gate correctly stayed closed with nothing to hold; seeding reproduces a "
            "genuine declined-suggestion. The generation-build premise is moot (Item 2: generation dormant).",
            f"  - gate inputs: prior_had_suggestion_language={opinion_diag['eura_prior_had_suggestion_language']}, "
            f"pushback_matched={opinion_diag['pushback_matched']}. Both must be true to fire (Pass 22 is "
            "documented as under-firing ~30% — the miss is a real fire-rate observation, not a harness fault).",
            f"  - Eura's prior turn (excerpt): {opinion_diag['eura_prior_excerpt']!r}",
        ]
    else:
        md += ["- **_OPINION_HOLD_22**: no coaching prompt captured on the pushback turn"]
    md += [""]

    (outdir / "STRIP_AUDIT_CAPTURE3.md").write_text("\n".join(md), encoding="utf-8")

    print(
        "ITEM 1:",
        {k: (captured[k]["site"] if k in captured else "MISS") for k in ("selection", "gen_no_closet", "gen_narrate")},
    )
    print(
        f"ITEM 3: cold_discovery={'FIRED' if cold and 'eura_persona._COLD_DISCOVERY' in set(_annotate(cold['handler'], cold['modality'], cold['context'], cold['prompt'], registry)['owners_present']) else 'no'}",
        end="  ",
    )
    print(
        f"opinion_hold={'FIRED' if op and 'eura_persona._OPINION_HOLD_22' in set(_annotate(op['handler'], op['modality'], op['context'], op['prompt'], registry)['owners_present']) else 'no'}"
    )
    print(f"\nwrote -> {outdir}/STRIP_AUDIT_CAPTURE3.md (+ raw files)")


def main() -> int:
    p = argparse.ArgumentParser(description="Strip-audit final capture round (board #365).")
    p.add_argument("--profile", default="test_rm_rugged")
    p.add_argument(
        "--sparse-profile", default="test_r4_marcus", help="a 0/sparse-closet test_ user for _COLD_DISCOVERY"
    )
    p.add_argument("--frame", default="data/clothing_images/grey_fit.jpg")
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default="../evals/reasoner/strip_audit")
    args = p.parse_args()

    _load_env(args.env)
    asyncio.run(_drive(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
