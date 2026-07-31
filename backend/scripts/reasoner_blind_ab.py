#!/usr/bin/env python3
"""BLIND fork-vs-prod A/B — the decisive merge-decision test (board #439).

For each photo it runs the CURRENT coaching endpoint (prod: evaluate_photo score_result) and the NEW
one (fork: the reasoner verdict voiced by the reverted narrator), and emits the two responses as
"A" / "B" with the arm mapping HIDDEN and shuffled per photo. Marcus reads the pairs and picks the
better one WITHOUT knowing which is which — never an LLM judge (that converges on base-model taste,
the thing we are trying to beat, #424 §6). The machine reports only the objective signals.

Outputs:
  <out>.html  — photo + question + response A + response B (blinded), for the human read
  <out>.key.json — the A/B -> arm mapping + objective signals, opened AFTER judging

FIXTURE DISCLOSURE (#420 §3): the local clothing_images fits are worn outfits but NOT Marcus's own,
so use-case fidelity is impressionistic; the fork-vs-prod comparison itself is unaffected. n is the
photo count — thin below ~15.

Usage (from backend/):
  python -m scripts.reasoner_blind_ab --images data/clothing_images \
     --profile test_rm_rugged --occasion "a night out" \
     --out ../evals/reasoner/blind_ab --env <repo>/backend/.env
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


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


def _expand(spec: str) -> list[Path]:
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    out: list[Path] = []
    for token in (t.strip() for t in spec.split(",") if t.strip()):
        p = Path(token)
        if p.is_dir():
            out.extend(sorted(f for f in p.iterdir() if f.suffix.lower() in exts))
        elif p.exists():
            out.append(p)
        else:
            raise SystemExit(f"image path not found: {token}")
    if not out:
        raise SystemExit("no images resolved from --images")
    return out


async def _coach(uuid: str, arm: str, verdict_dict, score_result, utterance: str, occasion: str) -> str:
    """One coaching arm. arm in {prod, fork}. prod = flag off + no verdict (score_result narrator);
    fork = flag on + verdict present (reasoner verdict, reverted narrator)."""
    from controller.mira_controller import MiraController

    if arm == "fork":
        os.environ["EURA_COACHING_FORK_ENABLED"] = "1"
    else:
        os.environ.pop("EURA_COACHING_FORK_ENABLED", None)
    try:
        controller = MiraController(user_id=uuid, modality="voice")
        controller.state.set_verdict(verdict_dict if arm == "fork" else None)
        await controller._build_coaching_context(utterance)
        resp = await controller._narrate_rating_coaching(
            base_response="(template)",
            score_result=dict(score_result),
            user_input=utterance,
            analysis_mode=False,
            occasion=occasion,
            occasion_known=True,
        )
    finally:
        os.environ.pop("EURA_COACHING_FORK_ENABLED", None)
    return (resp or "").strip()


async def _one_photo(path: Path, uuid: str, occasion: str, utterance: str) -> dict:
    from methods.rating import score_outfit_from_photo
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    img = path.read_bytes()
    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion=occasion,
        utterance=utterance,
        raw_ref=RawRef(image_url=str(path)),
    )
    # NEW brain: A+B+C -> the verdict the fork voices.
    ab = await run_ab(img, subject)
    art = await run_c(ab, session_id=path.name, turn_index=0, base_subject=subject, user_id=uuid)
    verdict_dict = artifact_to_dict(art)
    # CURRENT brain: evaluate_photo score_result the prod narrator voices.
    score_result = await score_outfit_from_photo(img, occasion=occasion)

    prod = await _coach(uuid, "prod", None, score_result, utterance, occasion)
    fork = await _coach(uuid, "fork", verdict_dict, score_result, utterance, occasion)

    # BLIND: shuffle which arm is A vs B, deterministically per photo name.
    rng = random.Random(f"blindab::{path.name}")
    if rng.random() < 0.5:
        a_arm, b_arm, a_txt, b_txt = "prod", "fork", prod, fork
    else:
        a_arm, b_arm, a_txt, b_txt = "fork", "prod", fork, prod

    return {
        "photo": path.name,
        "path": str(path),
        "question": utterance,
        "A": a_txt,
        "B": b_txt,
        # hidden — key file only:
        "_A_arm": a_arm,
        "_B_arm": b_arm,
        "_disposition": (art.derived.disposition if art and art.derived else None),
        "_prod_score": score_result.get("score"),
        "_prod_invented_fix": bool((score_result.get("fix") or {}).get("suggestion")),
    }


def _data_uri(path: str) -> str:
    b = Path(path).read_bytes()
    return f"data:image/jpeg;base64,{base64.standard_b64encode(b).decode('ascii')}"


def _render_html(rows: list[dict], profile: str, occasion: str) -> str:
    cards = []
    for i, r in enumerate(rows, 1):
        cards.append(
            f"""<section class="card">
  <div class="photo"><img src="{_data_uri(r["path"])}" alt="{html.escape(r["photo"])}"/></div>
  <div class="pair">
    <h2>{i}. {html.escape(r["photo"])} &middot; "{html.escape(r["question"])}"</h2>
    <div class="arm"><b>A</b><p>{html.escape(r["A"])}</p></div>
    <div class="arm"><b>B</b><p>{html.escape(r["B"])}</p></div>
    <div class="pick">Better: &nbsp; [ &nbsp; A &nbsp; ] &nbsp; [ &nbsp; B &nbsp; ] &nbsp; [ tie ]</div>
  </div>
</section>"""
        )
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>blind A/B &middot; {html.escape(profile)}</title>
<style>
  body {{ font: 15px/1.55 -apple-system, system-ui, sans-serif; margin:0; padding:24px; background:#0b0d10; color:#e7e9ec; }}
  h1 {{ font-size:19px; }} .note {{ color:#9fb4c8; }}
  .card {{ display:flex; gap:20px; margin:22px 0; padding:16px; background:#14181d; border-radius:10px; align-items:flex-start; }}
  .photo img {{ max-width:300px; max-height:420px; border-radius:8px; }}
  .pair {{ flex:1; min-width:0; }} .pair h2 {{ font-size:15px; color:#9fb4c8; margin:0 0 12px; }}
  .arm {{ background:#0b0d10; border-radius:8px; padding:12px 14px; margin:10px 0; }}
  .arm b {{ color:#7bd88f; }} .arm p {{ margin:6px 0 0; }}
  .pick {{ margin-top:12px; color:#c9a227; font-weight:600; }}
</style></head><body>
<h1>Blind A/B &middot; profile {html.escape(profile)} &middot; occasion "{html.escape(occasion)}" &middot; {len(rows)} outfits</h1>
<p class="note">For each outfit, pick the response that coaches you better — WITHOUT knowing which is the
current Eura and which is the new brain. A vs B is shuffled per outfit. Open the .key.json only after
you've judged them all.</p>
{"".join(cards)}
</body></html>"""


def _load_cache(cache_path: Path) -> list[dict]:
    """RESUMABLE (board #439): each photo's result is appended here as it completes, so a run killed by
    session teardown resumes instead of restarting. Returns the records already done."""
    if not cache_path.exists():
        return []
    out = []
    for line in cache_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


async def _drive(images: list[Path], profile: str, occasion: str, utterance: str, cache_path: Path) -> list[dict]:
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE name = %s", (profile,))
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"profile not found: {profile}")
    uuid = str(row["user_id"])

    done = _load_cache(cache_path)
    done_names = {r["photo"] for r in done}
    if done_names:
        print(f"  resuming — {len(done_names)} already done, skipping them", flush=True)
    rows: list[dict] = list(done)
    for path in images:
        if path.name in done_names:
            continue
        try:
            rec = await _one_photo(path, uuid, occasion, utterance)
            with cache_path.open("a", encoding="utf-8") as f:  # append+flush per photo = resumable
                f.write(json.dumps(rec) + "\n")
            rows.append(rec)
            print(f"  done {path.name} ({len(rows)}/{len(images)})", flush=True)
        except Exception as e:  # pragma: no cover — one bad photo must not sink the batch
            print(f"  ERROR {path.name}: {e}", flush=True)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Blind fork-vs-prod A/B for the merge decision.")
    ap.add_argument("--images", required=True, help="comma list of image files and/or directories")
    ap.add_argument("--profile", required=True, help="seeded test_ profile name")
    ap.add_argument("--occasion", default="a night out")
    ap.add_argument("--utterance", default=None, help="defaults to 'how does this look for <occasion>'")
    ap.add_argument("--limit", type=int, default=0, help="cap the number of photos (0 = all)")
    ap.add_argument("--out", default="../evals/reasoner/blind_ab")
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()

    _load_env(args.env)
    utterance = args.utterance or f"how does this look for {args.occasion}"
    images = _expand(args.images)
    if args.limit:
        images = images[: args.limit]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cache_path = out.with_suffix(".cache.jsonl")
    rows = asyncio.run(_drive(images, args.profile, args.occasion, utterance, cache_path))
    out.with_suffix(".html").write_text(_render_html(rows, args.profile, args.occasion), encoding="utf-8")
    key = [
        {k: r[k] for k in ("photo", "_A_arm", "_B_arm", "_disposition", "_prod_score", "_prod_invented_fix")}
        for r in rows
    ]
    out.with_suffix(".key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    print(f"\nwrote {out.with_suffix('.html')} ({len(rows)} outfits) + {out.with_suffix('.key.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
