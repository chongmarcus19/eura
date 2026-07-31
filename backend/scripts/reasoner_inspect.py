#!/usr/bin/env python3
"""LOCAL-FOLDER A/B/C inspection surface (board #356 item 1) — feed a local image, get the artifact
back next to the photo. NO Drive, NO Google, NO sheet: local files only (CD approved the local path
precisely because Drive resolution was the expensive part, not the surface).

For each local image it runs the full pipeline (A perception -> B verdict -> C fit) for one profile
(or a deliberate no-taste run) and emits a bundle: {photo, artifact}. With --html it writes a
self-contained page (photo embedded as a data URI + the pretty artifact) so Marcus and CD can
eyeball how she reasons without any external dependency.

This is an inspection surface over UNLABELED images: it produces IMPRESSIONS, not measurements
(#356). Nothing decided here is carried into a promotion argument — the labeled batch decides.

Usage (from backend/):
  python -m scripts.reasoner_inspect \
     --images data/clothing_images/grey_fit.jpg,data/clothing_images/80s_fit.jpg \
     --profile test_rm_rugged --env ../Mira/backend/.env \
     --out ../evals/reasoner/inspect --html
  # no --profile => a deliberate no-taste run (C treats lane alignment as unknown)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")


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


def _media_type(image_bytes: bytes) -> str:
    if image_bytes[:8].startswith(b"\x89PNG"):
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _expand_images(spec: str) -> list[Path]:
    """A comma list of image files and/or directories -> a flat list of image files."""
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


def _render_html(bundles: list[dict], profile: str | None) -> str:
    cards = []
    for b in bundles:
        img = b["photo"]["data_uri"]
        art = html.escape(json.dumps(b["artifact"], indent=2, ensure_ascii=False))
        disp = (b["artifact"].get("derived") or {}).get("disposition")
        cards.append(
            f"""<section class="card">
  <div class="photo"><img src="{img}" alt="{html.escape(b["photo"]["name"])}"/></div>
  <div class="art">
    <h2>{html.escape(b["photo"]["name"])} &middot; {html.escape(str(disp))}</h2>
    <pre>{art}</pre>
  </div>
</section>"""
        )
    who = html.escape(profile or "(no taste — lane alignment unknown)")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>reasoner inspect — {who}</title>
<style>
  body {{ font: 14px/1.5 -apple-system, system-ui, sans-serif; margin: 0; padding: 24px;
         background: #0b0d10; color: #e7e9ec; }}
  h1 {{ font-size: 18px; }}
  .card {{ display: flex; gap: 20px; margin: 20px 0; padding: 16px; background: #14181d;
          border-radius: 10px; align-items: flex-start; }}
  .photo img {{ max-width: 320px; max-height: 440px; border-radius: 8px; }}
  .art {{ flex: 1; min-width: 0; }}
  .art h2 {{ font-size: 15px; margin: 0 0 8px; color: #9fb4c8; }}
  pre {{ white-space: pre-wrap; word-break: break-word; margin: 0; font: 12px/1.45 ui-monospace,
        Menlo, monospace; max-height: 460px; overflow: auto; background: #0b0d10; padding: 12px;
        border-radius: 6px; }}
</style></head><body>
<h1>A/B/C inspection &middot; profile: {who} &middot; {len(bundles)} image(s) &middot; UNLABELED (impressions, not measurements)</h1>
{"".join(cards)}
</body></html>"""


async def _drive(args: argparse.Namespace) -> list[dict]:
    from services.reasoner import artifact_to_dict, run_outfit_photo
    from services.reasoner.schema import RawRef, SubjectBlock

    user_id = None
    if args.profile:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE name = %s", (args.profile,))
            row = cur.fetchone()
        if not row:
            raise SystemExit(f"profile not found in DB: {args.profile}")
        user_id = str(row["user_id"])

    images = _expand_images(args.images)
    bundles: list[dict] = []
    for path in images:
        img = path.read_bytes()
        subject = SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion=args.occasion,
            utterance=args.utterance,
            raw_ref=RawRef(image_url=str(path)),
        )
        art = await run_outfit_photo(
            session_id=f"inspect/{path.name}",
            turn_index=0,
            image_bytes=img,
            subject=subject,
            user_id=user_id,
        )
        d = artifact_to_dict(art)
        data_uri = f"data:{_media_type(img)};base64,{base64.standard_b64encode(img).decode('ascii')}"
        bundles.append(
            {
                "photo": {"name": path.name, "path": str(path), "data_uri": data_uri},
                "artifact": d,
            }
        )
        print(
            f"[inspect] {path.name}: "
            f"disp={art.derived.disposition} align={art.fit_block.direction_alignment.aligned} "
            f"fixes={len(art.fit_block.fixes)}"
        )
    return bundles


def main() -> int:
    p = argparse.ArgumentParser(description="Local-folder A/B/C inspection surface (no Drive/Google).")
    p.add_argument("--images", required=True, help="comma list of image files and/or directories")
    p.add_argument("--profile", default=None, help="seeded test_ profile name; omit for a no-taste run")
    p.add_argument("--occasion", default=None)
    p.add_argument("--utterance", default=None)
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default=None, help="output basename; writes <out>.json (+ <out>.html with --html)")
    p.add_argument("--html", action="store_true", help="also write a self-contained inspection page")
    args = p.parse_args()

    _load_env(args.env)
    bundles = asyncio.run(_drive(args))

    # Strip the (large) data URIs from the JSON bundle; the photo is referenced by path there and
    # embedded only in the HTML.
    json_bundles = [
        {"photo": {"name": b["photo"]["name"], "path": b["photo"]["path"]}, "artifact": b["artifact"]} for b in bundles
    ]
    payload = {"profile": args.profile, "n": len(bundles), "bundles": json_bundles}
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.with_suffix(".json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote {out.with_suffix('.json')}")
        if args.html:
            out.with_suffix(".html").write_text(_render_html(bundles, args.profile), encoding="utf-8")
            print(f"wrote {out.with_suffix('.html')}")
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
