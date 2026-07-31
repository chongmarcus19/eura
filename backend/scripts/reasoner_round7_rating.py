#!/usr/bin/env python3
"""Round 7 — fork-vs-prod on the RATING path (board #379 / #409 §1).

The fork's primary purpose: run the SAME rating scenario through BOTH arms and diff the coaching
RESPONSE. The diff is the convergence checklist and the first falsifiable evidence about whether the
strip DEGRADES coaching. Runnable today because slice 1 (styling_knowledge stripped, ~2,222 tokens)
and the 3A amendment (level in words, not a number) have both landed, so the fork materially differs
from prod on a rating turn.

Both arms share ONE canned scenario (same outfit, same utterance). PROD = flag off + no verdict
(narrator sources from score_result). FORK = flag on + verdict present (narrator voices the handed
verdict, level-not-number). Same MiraController, same coaching_context otherwise.

Checks the two written predictions:
  - 3A (f8ddc8c5, amended): prod leads with a NUMBER; fork speaks a LEVEL IN WORDS, no number. No
    B-register/clinical vocabulary in the fork's spoken line.
  - slice 1 (15e46ded): the fork's mechanics reasoning is voiced from B (attenuated delta expected —
    B already covers much of styling_knowledge). This half is qualitative — the responses are printed
    side by side for the human read.

Usage (from backend/):
  python -m scripts.reasoner_round7_rating --profiles test_rm_rugged,test_rm_minimal \
     --env <repo>/backend/.env
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# One scenario, shared by both arms. The score_result (prod input) and the verdict (fork input)
# describe the SAME outfit and the SAME fix, so any response difference is the strip + the narrator
# rewrite, not a different underlying read.
_UTTERANCE = "how does this look for date night"
_OCCASION = "date night"

_SCORE_RESULT = {
    "score": 7,
    "verdict": "Solid weekend-casual read; the proportions mostly work, but the ornate belt buckle fights the earth palette.",
    "reasoning": "The tailored jacket anchors it; the buckle is the one loud note.",
    "strengths": ["the tailored jacket anchors the whole thing"],
    "improvements": ["swap the ornate belt buckle for a plain brown work belt"],
    "fix": {"suggestion": "swap the ornate belt buckle for a plain brown work belt"},
}

_VERDICT = {
    "derived": {"disposition": "almost"},  # -> fork level word: CLOSE
    "verdict_block": {
        "verdict": {"judgment": "the palette is coherent but the ornate buckle pulls focus"},
        "whats_carrying_it": "the tailored jacket's clean line",
        "breaks": [
            {
                "id": "b1",
                "mechanic": "color",
                "what": "the ornate silver buckle fights the earth palette",
                "severity": "major",
            }
        ],
    },
    "fit_block": {"fixes": [{"rank": 1, "fix": "swap the ornate buckle for a plain brown work belt"}]},
}

_BASE = "You're at a solid 7 — the jacket's working; I'd swap that ornate buckle for a plain work belt."

# YES branch (board #413 §6): the modal disposition and the harder narrator case — no handed fix, so
# she must produce a satisfying agree-and-name off whats_carrying_it alone. Same outfit framing, but a
# clean read: no breaks, no fix.
_SCORE_RESULT_YES = {
    "score": 9,
    "verdict": "This really works — the whole thing is dialed and nothing's fighting.",
    "reasoning": "The tonal palette is carrying it; it just lands.",
    "strengths": ["the tonal palette is doing all the work"],
    "improvements": [],
    "fix": {},
}

_VERDICT_YES = {
    "derived": {"disposition": "yes"},  # -> fork level word: THIS WORKS
    "verdict_block": {
        "verdict": {"judgment": "cohesive tonal read, nothing fighting for attention"},
        "whats_carrying_it": "the tonal palette holding the whole look together",
        "breaks": [],
    },
    "fit_block": {"fixes": [], "enhancement": "a leather-strap watch would be the one flourish, if he wanted it"},
}

_BASE_YES = "That works — the tonal palette is doing all the work, it just lands."

_SCENARIOS = {
    "almost": (_SCORE_RESULT, _VERDICT, _BASE),
    "yes": (_SCORE_RESULT_YES, _VERDICT_YES, _BASE_YES),
}

# clinical / B-register vocabulary that should NOT surface in her spoken line (register-bleed check).
_CLINICAL = [
    "execution_score",
    "disposition",
    "occasion_floor",
    "formality_alignment",
    "silhouette_balance",
    "mechanic",
]


def _load_env(path: str) -> None:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


_NUM_WORDS = ("out of ten", "out of 10", "/10", "a seven", "seven out", "an eight", "solid 7", "solid seven")


def _spoken_number(resp: str) -> list[str]:
    """Signals that a numeric RATING was spoken (the thing 3A removes). Not just any digit."""
    low = resp.lower()
    hits = [w for w in _NUM_WORDS if w in low]
    if re.search(r"\b\d\s*/\s*10\b", low) or re.search(r"\b(gives? it (a|an)|i'?d give it|it'?s (a|an))\s*\d", low):
        hits.append("digit-rating")
    return hits


def _clinical_hits(resp: str) -> list[str]:
    low = resp.lower()
    return [w for w in _CLINICAL if w in low]


async def _one_arm(profile_uuid: str, fork: bool, scenario):
    from controller.mira_controller import MiraController

    score_result, verdict, base = scenario
    if fork:
        os.environ["EURA_COACHING_FORK_ENABLED"] = "1"
    else:
        os.environ.pop("EURA_COACHING_FORK_ENABLED", None)
    controller = MiraController(user_id=profile_uuid, modality="voice")
    controller.state.set_verdict(verdict if fork else None)
    resp = await controller._narrate_rating_coaching(
        base_response=base,
        score_result=dict(score_result),
        user_input=_UTTERANCE,
        analysis_mode=False,
        occasion=_OCCASION,
        occasion_known=True,
    )
    os.environ.pop("EURA_COACHING_FORK_ENABLED", None)
    return (resp or "").strip()


async def _drive(profiles: list[str], branch: str) -> int:
    from services.storage.closet_db import ClosetDatabase

    scenario = _SCENARIOS[branch]
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name, user_id FROM users WHERE name = ANY(%s)", (profiles,))
        name_to_uuid = {r["name"]: str(r["user_id"]) for r in cur.fetchall()}
    missing = [p for p in profiles if p not in name_to_uuid]
    if missing:
        raise SystemExit(f"profiles not found: {missing}")

    print(f"ROUND 7 — fork vs prod, RATING path, branch={branch} (disposition). One scenario, both arms.\n")
    for name in profiles:
        uuid = name_to_uuid[name]
        prod = await _one_arm(uuid, fork=False, scenario=scenario)
        fork = await _one_arm(uuid, fork=True, scenario=scenario)
        pn, fn = _spoken_number(prod), _spoken_number(fork)
        fc = _clinical_hits(fork)
        print("=" * 78)
        print(f"[{name}]")
        print(f"  PROD: {prod}  [ends-with-question: {prod.rstrip().endswith('?')}]")
        print(f"  FORK: {fork}  [ends-with-question: {fork.rstrip().endswith('?')}]")
        print("  --- 3A prediction (level-not-number) ---")
        print(f"    prod spoke a number: {'YES ' + str(pn) if pn else 'no'}")
        print(
            f"    fork spoke a number: {'YES ' + str(fn) + '  <-- PREDICTION FAILED' if fn else 'no  <-- as predicted'}"
        )
        print(f"    fork register-bleed (clinical vocab): {fc or 'none  <-- as predicted'}")
        # board #413 §4: diagnosis+fix+QUESTION check. The rating narrator (BOTH arms) instructs "one
        # short reaction question" (prod rating_handlers ~:719, fork ~:82), which conflicts with
        # core_coaching's ban (line 178). If BOTH arms ask questions at similar rate it is pre-existing.
        print("  --- slice 1 prediction (mechanics from B, no degradation) = HUMAN READ of the two lines above ---")
    print("\n" + "=" * 78)
    print("Report the observed delta against 15e46ded (slice 1) + f8ddc8c5 (3A amended), INCLUDING where wrong.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profiles", default="test_rm_rugged,test_rm_minimal")
    ap.add_argument("--branch", default="almost", choices=sorted(_SCENARIOS), help="disposition scenario")
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()
    _load_env(args.env)
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    return asyncio.run(_drive(profiles, args.branch))


if __name__ == "__main__":
    raise SystemExit(main())
