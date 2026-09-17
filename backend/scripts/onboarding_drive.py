#!/usr/bin/env python3
"""Walk a whole voice onboarding without a frontend, and show what Eura learned.

    # against a local server, with a persona answering in Eura's own TTS voice
    cd backend && python -m scripts.onboarding_drive --email you@example.com --password ...

    # no server, no audio: drive the store + extractors + writers directly
    cd backend && python -m scripts.onboarding_drive --offline --user-id <uuid>

WHY THIS EXISTS. The frontend is a separate workstream, and "does it work" is not
answered by unit tests here — it's answered by whether session 1 opens with Eura
knowing the person. This drives the real endpoints with real audio through real
Whisper, then prints the actual diff to `known_facts`, `taste_identity` and the
taste lanes so you can read what a user's first session would start from.

THE ANSWERS ARE SYNTHESIZED WITH OCTAVE — the same TTS that renders Eura's
questions — so the run exercises the genuine transcription path rather than a
stub. It is not a real human voice in a real room, so it flatters the speech half:
clean audio, no accent, no background noise. Treat a clean run here as "the
plumbing is connected", not as "transcription is good enough". The only test for
that is a person talking into a phone.

--offline skips the HTTP and audio layers entirely and drives the store,
extractors and writers in-process. Useful when you want to see the writer output
without spending Whisper and TTS calls, or when there's no server to point at.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("onboarding_drive")

# A persona with something to say for every prompt, written the way people
# actually talk — hedges, asides, an unfinished sentence. A persona that answers in
# clean catalogue phrases would make the extractors look better than they are.
PERSONA: dict[str, str] = {
    "intro_who": (
        "I'm Daniel, I'm a product designer, I live in East London. "
        "Most weeks are studio days, couple of client things, and I try to get out of the city at weekends."
    ),
    "style_now": (
        "Honestly pretty boring? Lots of navy and grey. "
        "Loose trousers, a decent knit, white trainers. I'd say workwear-ish but tidier than that sounds."
    ),
    "best_outfit": (
        "There was this navy suit I wore to my brother's wedding, with a white shirt, no tie. "
        "I felt like the sharpest guy in the room, honestly. "
        "I think it was that nothing was fighting anything else — it all just sat right."
    ),
    "never_wear": (
        "Anything shiny. No logos across the chest. And yellow — yellow makes me look like I'm ill. "
        "Skinny jeans, never again."
    ),
    "fit_body": (
        "Shirts are always tight across the shoulders and then baggy at the waist, which is annoying. "
        "I get sleeves shortened basically every time. Trouser hems too."
    ),
    "occasions": (
        "Client presentations mostly, so smart but not a suit. And dinners out. "
        "There's a wedding in September I have not thought about at all yet."
    ),
    "aspiration": (
        "Paul Newman, the old photos of him. And I like what Aime Leon Dore does, "
        "even if I'd never wear the loudest half of it. Nothing that looks like it's trying."
    ),
}


# --------------------------------------------------------------------------- #
# What Eura knows — before and after
# --------------------------------------------------------------------------- #


def snapshot(db, user_id: str) -> dict:
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT known_facts, taste_identity FROM users WHERE user_id = %s", (user_id,))
        row = cur.fetchone() or {}
    dna = db.get_user_style_preferences(user_id) or {}
    return {
        "known_facts": dict(row.get("known_facts") or {}),
        "taste_identity": dict(row.get("taste_identity") or {}),
        "aesthetic_references": (dna.get("style_preferences") or {}).get("aesthetic_references", []),
        "gravitates_toward": (dna.get("color_preferences") or {}).get("gravitates_toward", []),
        "color_avoids": (dna.get("color_preferences") or {}).get("avoids", []),
        "disliked_attributes": (dna.get("dislikes_constraints") or {}).get("attributes", []),
    }


def print_report(before: dict, after: dict) -> None:
    print("\n" + "=" * 72)
    print("WHAT EURA KNOWS THAT SHE DIDN'T BEFORE")
    print("=" * 72)

    facts_before, facts_after = before["known_facts"], after["known_facts"]
    print("\nknown_facts")
    for key in sorted(set(facts_before) | set(facts_after)):
        if facts_before.get(key) != facts_after.get(key):
            print(f"  + {key}: {facts_after.get(key)}")
    if facts_before == facts_after:
        print("  (unchanged)")

    identity = after["taste_identity"]
    print("\ntaste_identity")
    if identity:
        print(f"  anchor      : {identity.get('synthesized_anchor')}")
        print(f"  confidence  : {identity.get('confidence')}  (0.50 = the coaching inclusion threshold)")
        for phrase in identity.get("user_phrasing") or []:
            print(f"  their words : “{phrase}”")
    else:
        print("  (none written)")

    for lane in ("aesthetic_references", "gravitates_toward", "color_avoids", "disliked_attributes"):
        added = [t for t in after[lane] if t not in before[lane]]
        print(f"\n{lane}\n  {added or '(nothing added)'}")

    print("\n" + "-" * 72)
    print("THE ACTUAL TEST: run sandbox_coach on this user and read the opening turn.")
    print("Does she sound like she knows him? That's the only question that matters.")
    print("-" * 72 + "\n")


# --------------------------------------------------------------------------- #
# Offline — no server, no audio
# --------------------------------------------------------------------------- #


def scripted_answers():
    """The fixed persona in this file. Deterministic, free, and the default —
    a regression run should not depend on a model being up."""

    async def answer_for(prompt_id: str, question_text: str) -> str:
        return PERSONA[prompt_id]

    return answer_for


def qwen_answers(persona_path: str):
    """Answers from the Qwen box: a simulated user meeting Eura for the first time.

    Imported lazily so the backend never depends on `harness/` unless you ask for
    it, and so a missing vLLM server is an error at the point of use rather than
    at import.
    """
    import sys as _sys

    _sys.path.insert(0, str(_backend_root.parent))
    from harness.onboarding_persona import make_answer_source
    from harness.scenario import load_persona
    from harness.vllm_client import VLLMClient

    return make_answer_source(load_persona(persona_path), VLLMClient())


async def drive_offline(user_id: str, answer_for=None, persona_ref: str | None = None) -> int:
    """Store + extractors + writers, in-process. Skips HTTP, TTS and Whisper.

    `answer_for(prompt_id, question_text) -> str` is the seam: the scripted
    persona and the Qwen-backed one are interchangeable, and the walk itself never
    learns where its answers came from. That is what keeps a simulated run and a
    hand-driven one the same program.
    """
    from services.onboarding.voice import sequencing, store
    from services.onboarding.voice.extractors import extract_for_turn
    from services.onboarding.voice.finalize import finalize_run
    from services.onboarding.voice.manifest import audio_manifest_version
    from services.onboarding.voice.prompts import PROMPT_SET_VERSION
    from services.storage.closet_db import ClosetDatabase

    answer_for = answer_for or scripted_answers()
    db = ClosetDatabase()
    before = snapshot(db, user_id)

    run, resumed = store.start_or_resume_run(user_id, PROMPT_SET_VERSION, audio_manifest_version())
    logger.info(f"run {run.run_id} ({'resumed' if resumed else 'new'})")

    # I7 — the USER's half, kept so the scorecard can split a miss into its two
    # causes. A fact he never said and a fact the extractor dropped read identically
    # in a score and need opposite fixes; without this the four onboarding runs in the
    # 08-20 report could not be acted on in either direction.
    spoken: list[str] = []

    while True:
        turns = store.list_turns(run.run_id)
        step = sequencing.next_step(turns, store.get_run(run.run_id, user_id).reask_count)
        if step is None:
            break
        answer = await answer_for(step.prompt.prompt_id, step.text)
        spoken.append(answer)
        print(f"\n  EURA  {step.text}")
        print(f"  USER  {answer}")

        turn, _ = store.record_turn(
            run.run_id,
            user_id,
            step.sequence_num,
            step.prompt.prompt_id,
            step.prompt.version,
            answer,
            "ok",
            None,
            store.INPUT_TEXT,
        )
        result = await extract_for_turn(step.prompt.prompt_id, step.prompt.version, user_id, answer)
        store.set_extraction(turn.id, result.to_json(), result.status, result.confidence)
        print(f"        -> {result.status} | chips={result.chips} | {list(result.fields)}")

    store.mark_awaiting_finalize(run.run_id, user_id)
    summary = await finalize_run(run.run_id, user_id)
    print(f"\nfinalize: {json.dumps(summary, indent=2, default=str)}")

    after = snapshot(db, user_id)
    print_report(before, after)

    if persona_ref:
        # The persona file is ground truth: it said who he was, and this counts how
        # much of that survived the conversation. Scored here rather than eyeballed,
        # because the point of running this at volume is a number that moves when a
        # prompt changes.
        import sys as _sys

        _sys.path.insert(0, str(_backend_root.parent))
        from harness.onboarding_scorecard import score_run
        from harness.scenario import load_persona

        print(score_run(load_persona(persona_ref), after, transcript=" ".join(spoken)).render())

    return 0


# --------------------------------------------------------------------------- #
# Live — real endpoints, real audio, real Whisper
# --------------------------------------------------------------------------- #


async def drive_live(base_url: str, email: str, password: str, text_mode: bool = False) -> int:
    import httpx

    from services.hume.octave import synthesize_speech

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as http:
        login = await http.post("/auth/login", json={"email": email, "password": password})
        if login.status_code != 200:
            logger.error(f"login failed ({login.status_code}): {login.text[:200]}")
            return 1
        token = login.json()["data"]["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"

        state = (await http.get("/onboarding/state")).json()["data"]
        run_id = state["run_id"]
        logger.info(f"run {run_id} | {state['progress']['settled']}/{state['progress']['total']} settled")

        while not state["done"]:
            step = state["next_prompt"]
            print(f"\n  EURA  {step['text']}")

            # A re-ask has no persona answer of its own — repeat the one for the
            # prompt being re-asked, which is what a real user would do.
            answer = PERSONA[step["prompt_id"]]
            print(f"  USER  {answer}{'  [typed]' if text_mode else '  [spoken]'}")

            form = {
                "run_id": run_id,
                "prompt_id": step["prompt_id"],
                "sequence_num": step["sequence_num"],
                "action": "answer",
            }
            if text_mode:
                # The same endpoint and the same pipeline — this skips Whisper and
                # nothing else, which is what makes a text run a fair rehearsal of
                # a spoken one rather than a different program.
                form["transcript_text"] = answer
                response = await http.post("/onboarding/turn", data=form)
            else:
                form["client_duration_ms"] = 12000
                audio = await synthesize_speech(answer)
                response = await http.post(
                    "/onboarding/turn", data=form, files={"audio": ("answer.mp3", audio, "audio/mpeg")}
                )
            if response.status_code != 200:
                logger.error(f"turn failed ({response.status_code}): {response.text[:300]}")
                return 1
            state = response.json()["data"]
            print(f"        heard: {state.get('transcript')!r} [{state.get('transcript_status')}]")
            for entry in state["learned"]:
                if entry["status"] == "ok" and entry["chips"]:
                    print(f"        learned from {entry['prompt_id']}: {entry['chips']}")

        finalize = await http.post("/onboarding/finalize")
        print(f"\nfinalize: {json.dumps(finalize.json().get('data'), indent=2, default=str)}")
        return 0


def create_blank_user(name: str = "sim_onboarding", slug: str | None = None) -> str:
    """A bare `users` row and NOTHING else.

    Deliberately not `set_profile`: that seeds taste_identity and writes a
    `(seeded background)` row into distilled_sessions, which consumes one of the
    three coaching formation slots and makes a seeded persona's identity
    effectively unwritable. Onboarding would then look like it did nothing. The
    only honest starting state for measuring onboarding is empty.
    """
    import uuid as _uuid

    from services.storage.closet_db import ClosetDatabase

    # A HARNESS-OWNED IDENTITY, per board #778 ruling 2 — via the slug the MCP already speaks.
    #
    # The ruling says mint the onboarding user with a `test_` prefix. `users.user_id` is a UUID
    # column, so the prefix cannot live in the id. It does not need to: eura_mcp.profiles maps a
    # readable slug to a DETERMINISTIC uuid5, and it is the SLUG that carries the prefix and that
    # every guard checks — the MCP refuses to touch a slug that is not `test_*` ("protects real
    # users"), and harness.coach_loop refuses one too.
    #
    # So passing --user-slug here gives onboarding a harness identity that coach_drive is allowed
    # to accept, resolving to the same DB row on both sides, with no guard weakened anywhere. That
    # handoff is the whole cold-start chain — the one path 100% of TestFlight users walk, and the
    # one seam neither harness has ever crossed (see seed_args: "dropping the rest would be
    # testing onboarding, which already has its own harness").
    #
    # Imported rather than reimplemented: a second uuid5 with a copied namespace would be two
    # mappings that agree until the day they do not.
    if slug:
        from eura_mcp.profiles import slug_to_uuid

        user_id = slug_to_uuid(slug)
    else:
        user_id = str(_uuid.uuid4())
    db = ClosetDatabase()
    with db.get_connection() as conn:
        conn.cursor().execute("INSERT INTO users (user_id, name) VALUES (%s, %s)", (user_id, name))
    logger.info(f"created blank user {user_id}")
    # Machine-readable, on stdout, because the chain runs as two separate processes in two
    # different working directories and this id is the only thing that has to survive between
    # them. A log line a human can read is not a handoff.
    print(f"ONBOARDING_USER_ID={user_id}", flush=True)
    if slug:
        print(f"ONBOARDING_USER_SLUG={slug}", flush=True)
    return user_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Drive voice onboarding end to end")
    parser.add_argument("--offline", action="store_true", help="no server, no audio — store + extractors + writers")
    parser.add_argument("--user-id", help="user uuid (offline mode); omit to create a blank one")
    parser.add_argument(
        "--user-slug",
        help="create the blank user under a test_* harness slug so the coaching loop can be "
        "handed the SAME user afterwards (the cold-start chain, board #778)",
    )
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--email")
    parser.add_argument("--password")
    parser.add_argument("--text", action="store_true", help="live mode: type the answers instead of speaking them")
    parser.add_argument("--answers", choices=("scripted", "qwen"), default="scripted", help="where answers come from")
    parser.add_argument(
        "--persona", default="smoke_jordan", help="persona for --answers qwen (harness/personas/*.yaml)"
    )
    args = parser.parse_args()

    if args.offline:
        user_id = args.user_id or create_blank_user(slug=args.user_slug)
        source = qwen_answers(args.persona) if args.answers == "qwen" else scripted_answers()
        persona = args.persona if args.answers == "qwen" else None
        return asyncio.run(drive_offline(user_id, source, persona))

    if not (args.email and args.password):
        parser.error("live mode needs --email and --password (or use --offline)")
    return asyncio.run(drive_live(args.base_url, args.email, args.password, text_mode=args.text))


if __name__ == "__main__":
    # os._exit, NOT sys.exit — THE EXIT CODE HAS TO BE HONEST.
    #
    # This process finishes its work, prints its scorecard, and then dies during interpreter
    # shutdown, in a native destructor it does not own (torch / FashionCLIP / onnxruntime, all
    # imported transitively by the extractors):
    #
    #     CARRIED ACROSS: 9/13  (69% flat, 77% weighted)
    #     terminate called without an active exception
    #     Aborted (core dumped)
    #
    # A C++ abort after `main()` has already returned 0. Nothing is wrong with the run — the
    # user is written, the scorecard is printed — but the shell sees 134.
    #
    # WHAT THAT COST. `ssh_runner.trigger_coach(onboarding=True)` chains onboarding to coaching
    # with `&&`, deliberately: coaching a user that onboarding failed to fill produces a
    # scorecard about nothing. That guard was reading a corrupted signal, so the cold-start
    # chain — the path 100% of TestFlight users walk, and the reason `--onboarded` exists —
    # silently degraded to onboarding-only on every EC2 run. The onboarding half looked
    # perfect, which is why nobody caught it: the failure was in the half that never ran.
    #
    # `os._exit` skips interpreter finalization, so the destructors that abort never run. The
    # cost is that atexit hooks and GC finalizers are skipped too, which is safe here: this is
    # a leaf script, its DB writes are committed by the writers themselves, and the streams are
    # flushed explicitly below.
    #
    # Fixing it here rather than loosening the `&&` keeps the guard meaningful for every caller
    # — a real onboarding failure must still stop the chain.
    _rc = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_rc if isinstance(_rc, int) else 0)
