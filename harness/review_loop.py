"""A sim user talks to Eura, shows her a photo, and we keep what she thought.

The founder-review loop (plan: docs/plans/EURA_REVIEW_HARNESS_PLAN.md, board #771). Qwen holds a
persona, Eura is seeded with the matching profile, they have a real multi-turn conversation, and
somewhere in the middle the persona SENDS A PHOTO and asks about it.

WHAT MAKES THIS DIFFERENT FROM run_coach_loop, which it deliberately mirrors otherwise:

  * The photo is REAL PIXELS through `verdict_photo`, not `camera_result`. camera_result is
    scripted text plus a monkeypatched scorer plus a 1x1 stub PNG — every existing coach run and
    the whole eura-buildloop skill use it, and none of them have ever tested vision (ledger
    F-002).
  * The persona SEES the photo before writing its turn, so what it asks about actually relates
    to the pixels Eura receives.
  * We keep the VERDICT ARTIFACT, not just the flags. `verdict_active` and `verdict_disposition`
    say which arm ran; they say nothing about what she read, weighed or concluded — and her
    reasoning is the entire point of a review harness.

WHAT THIS LOOP DOES NOT DO: grade. v1 produces transcripts for a founder to read. The flags in
the report point at turns worth reading; they do not score them. A model that both produces and
judges behaviour is marking its own homework, and CD ruled v1 ungraded in #768.

COMMERCE IS NOT HERE. The should-I-buy arm needs a product bank and `product_record` wiring, and
Wahab moved it to v2 so the on-body arm ships first. Nothing in this file assumes it is coming,
but nothing forecloses it either: `Turn.photo` already carries enough to say which bank a photo
came from.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .coach_loop import REASONED_TURN_FIELDS, eura_text, seed_args
from .review_bank import AUDIT_POOL, Photo
from .scenario import Persona

__all__ = ["ReviewRun", "ReviewTurn", "run_review_loop"]


@dataclass
class ReviewTurn:
    n: int
    said: str = ""
    eura: str = ""
    error: str = ""
    #: The photo sent ON THIS TURN, or None. Carries the Drive id so a run replays against the
    #: same pixels rather than the same filename — a folder's contents can change under a name.
    photo: dict[str, Any] | None = None
    intent: str = ""
    knowledge_fired: list[Any] = field(default_factory=list)
    latency_ms: Any = None
    build_loop: dict[str, Any] = field(default_factory=dict)
    #: The REASONED_TURN_FIELDS flags, imported rather than re-listed — phase2's docstring is
    #: explicit that a second copy of that tuple is "exactly the drift this project keeps paying
    #: for", and it is right.
    reasoned: dict[str, Any] = field(default_factory=dict)
    #: THE FULL VERDICT ARTIFACT, present only on a turn that computed one. This is what a
    #: founder actually reads: OBSERVATION -> READ -> ROOM -> TASTE -> CALL, in her own structure.
    verdict: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = {
            "n": self.n, "said": self.said, "eura": self.eura, "intent": self.intent,
            "knowledge_fired": self.knowledge_fired, "latency_ms": self.latency_ms,
            "build_loop": self.build_loop, "reasoned": self.reasoned,
        }
        if self.photo:
            d["photo"] = self.photo
        if self.verdict is not None:
            d["verdict"] = self.verdict
        if self.error:
            d["error"] = self.error
        return d


@dataclass
class ReviewRun:
    persona_id: str
    user_id: str
    cold: bool = False
    scenario: dict[str, Any] = field(default_factory=dict)
    photo: dict[str, Any] | None = None
    turns: list[ReviewTurn] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def verdict_turns(self) -> list[ReviewTurn]:
        return [t for t in self.turns if t.verdict is not None]

    def transcript(self) -> str:
        """The human read. Photos are marked inline because a transcript that does not say a
        photo was sent reads like Eura volunteering an opinion out of nowhere."""
        out: list[str] = []
        for t in self.turns:
            if t.photo:
                out.append(f"[sends photo: {t.photo.get('name')}]")
            if t.said:
                out.append(f"USER: {t.said}")
            if t.eura:
                out.append(f"EURA: {t.eura}")
            if t.error:
                out.append(f"[turn {t.n} error: {t.error}]")
        return "\n\n".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "user_id": self.user_id,
            "closet": "cold" if self.cold else "warm",
            "scenario": self.scenario,
            "photo": self.photo,
            "turn_count": len(self.turns),
            "verdict_turn_count": len(self.verdict_turns),
            "turns": [t.to_dict() for t in self.turns],
            "errors": self.errors,
            "notes": self.notes,
        }


async def run_review_loop(
    persona: Persona,
    driver: Any,
    mcp: Any,
    user_id: str,
    photo: Photo | None,
    *,
    turns: int = 6,
    photo_turn: int = 2,
    photo_folder: str = AUDIT_POOL,
    seeds: list[str] | None = None,
    scenario: dict[str, Any] | None = None,
    cold: bool = False,
    reset_first: bool = True,
    out_path: Path | None = None,
    photo_bytes_fn: Any = None,
) -> ReviewRun:
    """Seed the persona, converse for `turns`, and send `photo` on `photo_turn`.

    `photo_turn` defaults to 2 rather than 1 deliberately. A conversation that opens with a photo
    gives THE ROOM no occasion to work from, so it either asks for one or guesses — which is a
    real behaviour worth testing, but it is the Case-A occasion gate, not the coaching read. One
    turn of context first means the photo lands in a conversation rather than replacing it.

    A missing photo is NOT an error. The women's arm is thin (ledger F-009) and a pool with no
    match for a persona should produce a text-only run plus a loud note, not a dead run.

    `photo_bytes_fn` overrides how the persona's copy of the pixels is fetched. It exists so a
    dry run can exercise the PHOTO PATH without Drive credentials — a dry run that silently skips
    the photo turn is proving the shape of a different run than the one that will execute.
    """
    scenario = scenario or {}
    run = ReviewRun(persona_id=persona.id, user_id=user_id, cold=cold, scenario=scenario,
                    photo=photo.to_dict() if photo else None)
    seeds = seeds or []

    def _persist() -> ReviewRun:
        """Write on EVERY exit, including aborted ones — the run that died at the seed is exactly
        the one someone needs the record of."""
        if out_path:
            out_path.write_text(json.dumps(run.to_dict(), indent=2, default=str), encoding="utf-8")
        return run

    if photo is None:
        run.notes.append(
            f"NO PHOTO: the pool had no match for this persona, so this run is TEXT ONLY and "
            f"says nothing about her read. Pool: {photo_folder!r}."
        )

    prefix = getattr(mcp, "USER_PREFIX", "test_")
    if not user_id.startswith(prefix):
        run.errors.append(f"user_id must start with {prefix!r} for {type(mcp).__name__}: {user_id!r}")
        return _persist()

    # The brief and the seed must describe the same world, or the transcript reads like a
    # stylist who forgot a closet she was never given. Same check run_coach_loop makes.
    if bool(getattr(driver, "closet_known", True)) == bool(cold):
        run.notes.append(
            f"driver/seed disagree: brief has closet_known="
            f"{getattr(driver, 'closet_known', True)} but the run is "
            f"{'COLD' if cold else 'WARM'}"
        )

    if reset_first:
        try:
            await mcp.reset(user_id)
        except Exception as e:  # noqa: BLE001 — a fresh user has nothing to reset
            run.notes.append(f"reset: {type(e).__name__}: {e}")

    try:
        await mcp.set_profile(user_id, seed_args(persona, scenario, cold=cold))
    except Exception as e:  # noqa: BLE001
        run.errors.append(f"set_profile: {type(e).__name__}: {e}")
        return _persist()

    eura_said = ""
    for i in range(1, turns + 1):
        turn = ReviewTurn(n=i)
        seed = seeds[i - 1] if i - 1 < len(seeds) else ""
        sending = photo is not None and i == photo_turn

        # ---- the user's turn ------------------------------------------------
        try:
            if sending:
                image_bytes = (photo_bytes_fn or _photo_bytes)(photo, photo_folder)
                turn.said = await driver.next_turn_with_photo(eura_said, image_bytes, seed=seed)
                turn.photo = photo.to_dict()
            else:
                turn.said = await driver.next_turn(eura_said, seed=seed)
        except Exception as e:  # noqa: BLE001
            turn.error = f"persona: {type(e).__name__}: {e}"
            run.errors.append(f"turn {i}: {turn.error}")
            run.turns.append(turn)
            break  # no user turn means nothing to send; carrying on would fake it

        # ---- Eura's turn ----------------------------------------------------
        kwargs: dict[str, Any] = {}
        if sending:
            kwargs = {"verdict_photo": photo.name, "photo_folder": photo_folder}
        try:
            result = await mcp.send_message(user_id, turn.said, **kwargs)
            turn.eura = eura_text(result)
            if isinstance(result, dict):
                bl = result.get("build_loop")
                turn.build_loop = bl if isinstance(bl, dict) else {}
                turn.intent = str(result.get("intent") or "")
                fired = result.get("knowledge_fired")
                turn.knowledge_fired = list(fired) if isinstance(fired, list) else []
                turn.latency_ms = result.get("latency_ms")
                turn.reasoned = {k: result.get(k) for k in REASONED_TURN_FIELDS if k in result}
                v = result.get("verdict")
                turn.verdict = v if isinstance(v, dict) else None

                if sending and turn.verdict is None:
                    # The photo went and no reasoning came back. Loud, because the transcript
                    # alone cannot tell this apart from Eura simply choosing not to comment.
                    run.notes.append(
                        f"turn {i}: photo sent but NO verdict artifact returned "
                        f"(verdict_active={result.get('verdict_active')!r}) — her read is missing "
                        f"from this run, not merely unspoken"
                    )
            if not turn.eura:
                keys = ", ".join(sorted(result)[:8]) if isinstance(result, dict) else type(result).__name__
                run.notes.append(f"turn {i}: no spoken line in the reply (keys: {keys})")
            eura_said = turn.eura
        except Exception as e:  # noqa: BLE001
            turn.error = f"eura: {type(e).__name__}: {e}"
            run.errors.append(f"turn {i}: {turn.error}")
        run.turns.append(turn)

    # The pooled controller holds ONE fixed session_id and distill uses ON CONFLICT DO NOTHING,
    # so without eviction only the first session of a batch ever distils.
    try:
        await mcp.end_session(user_id)
    except Exception as e:  # noqa: BLE001 — advisory; the transcript is already captured
        run.notes.append(f"end_session: {type(e).__name__}: {e}")

    return _persist()


def _photo_bytes(photo: Photo, folder: str) -> bytes:
    """The pixels for the persona's own look.

    Fetched HERE and sent to Eura BY NAME, which is deliberate asymmetry rather than an
    oversight. The persona needs bytes in its prompt; Eura's side resolves the name itself and
    caches it, so handing her bytes too would move a megabyte through the MCP for no gain. Both
    sides end up reading the same cached file.
    """
    import sys

    backend = Path(__file__).resolve().parents[1] / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from board_mcp.pipeline_inspect import load_image

    return load_image(photo.name, folder)
