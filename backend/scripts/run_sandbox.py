#!/usr/bin/env python3
"""Drive the persistent Eura sandbox from the CLI (CD #294) — FOUNDER-RUN live smoke.

The persistent all-in-one loop: show clothes -> coach -> feed -> react -> leave -> come back.
State persists (closet + taste in the DB; the Mart ledger + feed in local JSON), so re-running
`feed` for the same user later returns the evolved drop — the whole point of the sandbox.

Needs, on your machine (CV + feed legs are live): CV weights (FASHN/FashionCLIP) + OPENAI_API_KEY
+ ANTHROPIC_API_KEY + SERPAPI_KEY, and a Postgres with migration 042. The test_sim_* guardrail +
lockstep reset keep the DB + local store clean (prod-is-dev, CD #289).

Usage (from backend/):
    python -m scripts.run_sandbox create test_sim_rugged --persona marcus
    python -m scripts.run_sandbox show   test_sim_rugged --folder ../evals/sandbox/rugged
    python -m scripts.run_sandbox coach  test_sim_rugged --text "heading to dinner, what works?"
    python -m scripts.run_sandbox feed   test_sim_rugged
    python -m scripts.run_sandbox react  test_sim_rugged --feedback "less streetwear, more old-money"
    python -m scripts.run_sandbox feed   test_sim_rugged          # the evolved drop
    python -m scripts.run_sandbox delta  test_sim_rugged
    python -m scripts.run_sandbox snapshot test_sim_rugged
    python -m scripts.run_sandbox reset  test_sim_rugged
    python -m scripts.run_sandbox list
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _pp(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


async def _amain(args) -> int:
    from services.sim.harness.live import build_live_sandbox
    from services.sim.harness.sourcer import source_local_folder

    sb = build_live_sandbox(replay=args.replay)
    cmd = args.command

    if cmd == "create":
        if args.persona:
            from services.sim.harness.personas import build_sim_persona

            persona = build_sim_persona(args.persona, blank=args.blank)
            persona.slug = args.user
            _pp(sb.create(persona))
        else:
            _pp(sb.create(args.user))
    elif cmd == "show":
        images = source_local_folder(args.folder, persona_id=args.user)
        if args.limit:
            images = images[: args.limit]
        _pp(sb.show(args.user, images))
    elif cmd == "coach":
        _pp(await sb.coach(args.user, args.text, shop=args.shop))
    elif cmd == "feed":
        out = await sb.feed(args.user, regen=not args.no_regen)
        getattr(sb, "_frozen", None) and sb._frozen.flush()
        _pp(out)
    elif cmd == "react":
        out = await sb.react(args.user, signal=args.signal, ref=args.ref, feedback=args.feedback)
        getattr(sb, "_frozen", None) and sb._frozen.flush()
        _pp(out)
    elif cmd == "view":
        out = sb.view(args.user, bake_images=not args.no_images, write=True)
        _pp(out)
        if out.get("path") and not args.no_open:
            import webbrowser

            webbrowser.open(Path(out["path"]).resolve().as_uri())
    elif cmd == "delta":
        _pp(sb.delta(args.user))
    elif cmd == "snapshot":
        _pp(sb.snapshot(args.user))
    elif cmd == "reset":
        _pp(sb.reset(args.user))
    elif cmd == "list":
        _pp({"users": sb.list_users()})
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "command",
        choices=["create", "show", "coach", "feed", "react", "view", "delta", "snapshot", "reset", "list"],
    )
    ap.add_argument("user", nargs="?", default=None, help="the test_sim_* user slug (omit for `list`)")
    ap.add_argument("--persona", help="create: seed from a roster persona (marcus/dev/theo/cole)")
    ap.add_argument("--blank", action="store_true", help="create: blank base (bare user row, elicitation axis)")
    ap.add_argument("--folder", help="show: directory of garment photos (Mode A)")
    ap.add_argument("--limit", type=int, default=0, help="show: cap images (0 = all)")
    ap.add_argument("--text", help="coach: the user's message")
    ap.add_argument("--shop", default="default", help="coach: shop gate (default/on/off)")
    ap.add_argument("--no-regen", action="store_true", help="feed: return the persisted drop as-is (no rebuild)")
    ap.add_argument("--signal", help="react: positive/negative/interest")
    ap.add_argument("--ref", help="react: the card ref (look_id / title / brand)")
    ap.add_argument("--feedback", help="react: typed feedback text")
    ap.add_argument("--replay", action="store_true", help="use frozen replay (offline, zero-cost)")
    ap.add_argument("--no-images", action="store_true", help="view: skip image baking (placeholder tiles)")
    ap.add_argument("--no-open", action="store_true", help="view: don't auto-open the board in a browser")
    args = ap.parse_args()
    if args.command != "list" and not args.user:
        ap.error(f"`{args.command}` requires a user slug")
    if args.command == "show" and not args.folder:
        ap.error("`show` requires --folder")
    if args.command == "coach" and not args.text:
        ap.error("`coach` requires --text")
    if args.command == "react" and not (args.signal or args.feedback):
        ap.error("`react` requires --signal (+ --ref) or --feedback")
    raise SystemExit(asyncio.run(_amain(args)))


if __name__ == "__main__":
    main()
