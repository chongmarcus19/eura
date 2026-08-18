#!/usr/bin/env python3
"""Round 7 — REAL photo through a REAL B (board #424). The first non-canned run.

A+B run ONCE per photo (real verdict + real B fired entries). run_c runs per profile (real C
enhancement + C fired entries) -> the C-differentiation axis. Then the coaching render runs THREE ways
for a couple of profiles against the held real artifact:
  - fork arm 1: flag on, verdict present, selector injection PRESENT
  - fork arm 2: flag on, verdict present, selector injection STRIPPED (disable_knowledge_injection)
  - prod: flag off, no verdict, narrator sources from a REAL score_outfit_from_photo score_result
arm1 vs arm2 = artifact 2 (#424 §3); fork vs prod = slice 1. Fired entries reported BY ID for both the
B call and the coaching call (#424 §4).

FIXTURE-DISCLOSURE (#420 §3): photos are local worn-outfit *_fit.jpg, not Marcus's own fits — use-case
fidelity is impressionistic; the objective axes (fired entries, C differentiation, artifact-2 delta,
diet) are unaffected. Per #424 §6, verdict-GOODNESS stays impressionistic and is NOT a result.

Usage (from backend/):
  python -m scripts.reasoner_round7_realphoto --photo data/clothing_images/grey_fit.jpg \
     --profiles test_rm_rugged,test_rm_street,test_rm_oldmoney_student,test_rm_minimal \
     --coaching-profiles test_rm_rugged,test_rm_minimal --env <repo>/backend/.env
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_UTTERANCE = "how does this look for date night"
_OCCASION = "date night"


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


def _slugs(knowledge_fired) -> list[str]:
    """Fired-entry slugs from a reasoner knowledge_fired list (KnowledgeFired dicts)."""
    out = []
    for k in knowledge_fired or []:
        if isinstance(k, dict):
            out.append(str(k.get("slug") or k.get("id") or k))
        else:
            out.append(str(getattr(k, "slug", k)))
    return out


def _coaching_slugs(ctx: dict) -> list[str]:
    """What the COACHING selector fires for this context (the other knowledge path, #424 §4)."""
    try:
        from services.fashion.knowledge_selector import select_knowledge

        entries = select_knowledge(ctx) or []
        # entries carry a readable `rule` (the reasoner maps rule->slug); slug is not a raw-entry field
        return [str(e.get("rule") or e.get("slug") or e.get("id") or "?") for e in entries if isinstance(e, dict)]
    except Exception as e:  # pragma: no cover — diagnostic only
        return [f"<select_knowledge error: {e}>"]


async def _coach(uuid: str, arm: str, verdict_dict, score_result):
    """One coaching render arm. arm in {fork1, fork2, prod}. Returns (response, coaching_slugs).

    The arms are now separated by the VERDICT alone (set_verdict below), not by a flag: the flag
    stopped being read at #563 and the fork builder is gone at board #3. `prod` gets no verdict, so
    the reasoned section does not render; the fork arms get one.
    """
    import prompts.eura_coaching_system as ecs
    from controller.mira_controller import MiraController

    orig = ecs.build_coaching_prompt
    if arm == "fork2":  # strip the selector injection from the coaching prompt (#424 §3)
        ecs.build_coaching_prompt = lambda ctx: orig(ctx, disable_knowledge_injection=True)
    try:
        controller = MiraController(user_id=uuid, modality="voice")
        controller.state.set_verdict(verdict_dict if arm != "prod" else None)
        ctx = await controller._build_coaching_context(_UTTERANCE)
        cslugs = [] if arm == "fork2" else _coaching_slugs(ctx)
        resp = await controller._narrate_rating_coaching(
            base_response="(template)",
            score_result=dict(score_result),
            user_input=_UTTERANCE,
            analysis_mode=False,
            occasion=_OCCASION,
            occasion_known=True,
        )
    finally:
        ecs.build_coaching_prompt = orig
    return (resp or "").strip(), cslugs


async def _drive(photo: str, profiles: list[str], coaching_profiles: list[str]) -> int:
    from methods.rating import score_outfit_from_photo
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name, user_id FROM users WHERE name = ANY(%s)", (profiles,))
        name_to_uuid = {r["name"]: str(r["user_id"]) for r in cur.fetchall()}
    missing = [p for p in profiles if p not in name_to_uuid]
    if missing:
        raise SystemExit(f"profiles not found: {missing}")

    def subject_for() -> SubjectBlock:
        return SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion=_OCCASION,
            utterance=_UTTERANCE,
            raw_ref=RawRef(image_url=photo),
        )

    img = Path(photo).read_bytes()
    print(
        f"ROUND 7 REAL — {Path(photo).name}. FIXTURE: local worn fit (not Marcus's own); use-case fidelity impressionistic.\n"
    )

    # A+B once (real verdict + real B fired entries)
    ab = await run_ab(img, subject_for())
    vb = ab.verdict
    print("=== B (taste-blind verdict, ran once) ===")
    print(f"  judgment={vb.verdict.judgment!r}")
    print(f"  whats_carrying_it={vb.whats_carrying_it!r}")
    print(f"  aesthetic={vb.aesthetic} occasion_read={vb.occasion_read!r}")
    print(f"  breaks={[(b.mechanic, b.severity, b.what[:60]) for b in vb.breaks]}")
    print(f"  B FIRED ENTRIES (by id): {_slugs(vb.knowledge_fired)}")

    # prod's real score_result (Vision), once
    score_result = await score_outfit_from_photo(img, occasion=_OCCASION)
    print(
        f"\n=== prod score_outfit_from_photo: score={score_result.get('score')} fix={(score_result.get('fix') or {}).get('suggestion')!r} ==="
    )

    # C per profile -> enhancement + C fired entries (the C-differentiation axis)
    print("\n=== C per profile (enhancement = the FREEST thing C produces; differ-by-taste = C working) ===")
    artifacts: dict[str, dict] = {}
    for name in profiles:
        art = await run_c(
            ab, session_id=Path(photo).name, turn_index=0, base_subject=subject_for(), user_id=name_to_uuid[name]
        )
        artifacts[name] = artifact_to_dict(art)
        fb = art.fit_block
        print(f"  [{name}] disposition={art.derived.disposition} enhancement={fb.enhancement!r}")
        print(f"           fixes={[f.fix[:50] for f in fb.fixes]} C_fired={_slugs(fb.knowledge_fired)}")

    # coaching render, 3 arms, for a couple of profiles
    print("\n=== coaching render: fork arm1 (knowledge) vs fork arm2 (stripped) vs prod ===")
    for name in coaching_profiles:
        uuid = name_to_uuid[name]
        vd = artifacts[name]
        prod_r, prod_s = await _coach(uuid, "prod", vd, score_result)
        f1_r, f1_s = await _coach(uuid, "fork1", vd, score_result)
        f2_r, _ = await _coach(uuid, "fork2", vd, score_result)
        print(f"\n  [{name}]")
        print(f"    PROD  : {prod_r}")
        print(f"    FORK1 : {f1_r}")
        print(f"    FORK2 : {f2_r}   (selector injection stripped)")
        print(f"    coaching FIRED (prod)={prod_s}")
        print(f"    coaching FIRED (fork1)={f1_s}   (fork2 stripped by construction)")
        print("    ARTIFACT-2 delta = FORK1 vs FORK2 (human read); SLICE 1 = FORK1 vs PROD (human read)")
    print(
        "\nNOTE (#424 §6): verdict-GOODNESS is impressionistic, NOT a result. Objective axes: fired entries, C differ-by-taste, artifact-2 delta."
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", required=True)
    ap.add_argument("--profiles", default="test_rm_rugged,test_rm_street,test_rm_oldmoney_student,test_rm_minimal")
    ap.add_argument("--coaching-profiles", dest="coaching_profiles", default="test_rm_rugged,test_rm_minimal")
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()
    _load_env(args.env)
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    coaching = [p.strip() for p in args.coaching_profiles.split(",") if p.strip()]
    return asyncio.run(_drive(args.photo, profiles, coaching))


if __name__ == "__main__":
    raise SystemExit(main())
