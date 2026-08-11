"""SOURCE THE ROUND 4 PHOTO SET FROM REDDIT — board #665 -> #673 probe -> #674 ruling.

WHY REDDIT AND NOT A FASHION DATASET (#667, founder ruling). DeepFashion and its relatives are
e-commerce and catalog poses built for clothing RECOGNITION. Round 4 tests whether the pipeline
survives what a user actually sends: a real person, a phone camera, a bathroom mirror, bad light.
Outfit-feedback subreddits are literally that, posted publicly for reactions.

WHY r/outfits AND r/streetwear AND NOT WAYWT (#673 probe -> #674). The #669 design named
r/malefashionadvice WAYWT threads. THE PROBE FOUND THEM DEAD: the daily thread carries 9 comments
and ZERO image links, and a year of search returns two results, one a 2015 retrospective. r/outfits
carries images on 12 of 12 top posts with 400-2600 comments, and the titles ARE the use case — "Am I
about to get made fun of?", "Does this top work with denim shorts?". It is also structurally better:
one post is one outfit with its own thread, so nothing has to be reconstructed from a mega-thread.

NO COMMENT CAPTURE (#674 ruling 2). The #669 calibration layer is DROPPED. The probe showed the
top-voted replies are social approval — "I love this look!!" — not
coaching. Comparing a stylist read against a popularity signal cannot distinguish "she is right" from
"the community was being kind", so the comparison was never going to mean what it was meant to. The
provenance sidecar keeps the SOURCE URL and drops the feedback field.

WHAT THIS DOES NOT PROMISE. The spread at #665 is a TARGET, not a guarantee. Bucketing is by SEARCH
QUERY, so a photo lands in "business" because it was found by an office-wear search, not because
anything verified the garment. THE ACHIEVED SPREAD IS REPORTED AT THE END AND WILL NOT MATCH THE
TARGET EXACTLY. Do not read the bucket as a label — it is a sourcing trace. The only labels that
count in Round 4 are the blind founder rulings, which is the whole point of #661.

Images download at ORIGINAL RESOLUTION from i.redd.it — the probe pulled 3024x4032 at 1.05MB, so
these are the poster's actual phone files rather than thumbnails or renders.

Run:  python -m scripts.source_reddit_photos --target 100          (download + write provenance)
      python -m scripts.source_reddit_photos --target 100 --upload (also push to the Drive folder)
      python -m scripts.source_reddit_photos --dry-run             (list what it WOULD take)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

STAGING = _BACKEND / "data/reddit_source"
PROVENANCE = STAGING / "provenance.json"
DRIVE_FOLDER = "Eura Visual QA (pipeline)"
DAEMON = "http://127.0.0.1:10086/command"

# BUCKET -> (subreddit, search query or listing). The bucket is a SOURCING TRACE, not a label: it
# records which search surfaced the photo, nothing more. Targets are from #665 and are approximate.
BUCKETS: list[tuple[str, int, list[tuple[str, str]]]] = [
    ("casual_streetwear", 20, [("streetwear", ""), ("outfits", "casual fit")]),
    (
        "smart_casual",
        20,
        [("outfits", "smart casual"), ("fashionadvice", "smart casual"), ("outfits", "date night outfit")],
    ),
    (
        "business_office",
        15,
        [
            ("outfits", "work outfit office"),
            ("malefashionadvice", "business casual"),
            ("femalefashionadvice", "work outfit"),
        ],
    ),
    # r/weddingattireapproval is the single best-matched source we have: the premise of every post is
    # "here is my outfit, is it right for THIS OCCASION", which is Eura's turn including the occasion.
    (
        "formal",
        10,
        [("weddingattireapproval", ""), ("outfits", "wedding guest suit"), ("malefashionadvice", "wedding")],
    ),
    ("athletic", 15, [("outfits", "gym fit"), ("outfits", "athleisure"), ("streetwear", "athleisure")]),
    ("layered_outerwear", 10, [("techwear", ""), ("rawdenim", ""), ("outfits", "coat jacket layering")]),
    ("eclectic", 10, [("streetwear", "fit check"), ("outfits", "thrift fit"), ("femalefashionadvice", "")]),
    # THE FIT-ISSUE BUCKET IS A SELECTION-BIAS PROBLEM, NOT A SEARCH PROBLEM (#666, #671).
    # r/outfits is people who think they look good — that is why they posted. The photos where
    # perception has to DISCRIMINATE rather than agree live where the premise is that something is
    # wrong or uncertain: r/tailoring is people showing garments that do not fit and asking what to
    # alter, and the advice subs are entered from doubt. Same reason WAYWT would never have yielded
    # them even when it was alive.
    (
        "fit_issue",
        18,
        [
            ("tailoring", ""),
            ("askmenfashionadvice", ""),
            ("fashionadvice", "does this fit"),
            ("outfits", "does this fit"),
        ],
    ),
]

# PASS 2 (#675 follow-up). The first pass returned 88 but with two defects visible only once the
# images were LOOKED AT: the gender split came back roughly inverted against the 70-75 mens target
# (r/outfits skews female, and "wedding guest"/dress-related queries made it worse), and the athletic
# bucket landed 2 of 15. This pass is mens-weighted and gap-directed. It is additive — pass 1 output
# is kept, deduped by image URL.
BUCKETS_PASS2: list[tuple[str, int, list[tuple[str, str]]]] = [
    ("mens_casual", 18, [("malefashionadvice", ""), ("mensfashion", ""), ("streetwear", "fit")]),
    (
        "mens_smart",
        14,
        [("malefashionadvice", "business casual"), ("mensfashion", "smart casual"), ("malefashion", "")],
    ),
    ("athletic", 16, [("athleisure", ""), ("gymfits", ""), ("malefashionadvice", "gym"), ("streetwear", "gym fit")]),
    ("mens_formal", 10, [("malefashionadvice", "suit"), ("weddingattireapproval", "suit"), ("mensfashion", "suit")]),
    (
        "mens_fit_issue",
        14,
        [("malefashionadvice", "does this fit"), ("mensfashion", "fit check"), ("tailoring", "suit")],
    ),
]

# PASS 3 (#678). The counted split after pass 2 was 45 mens / 63 womens = 42% mens against a 70-75%
# target. Addition alone cannot fix that — holding 63 womens fixed, 70% would need ~145 mens. So this
# pass is MENS-ONLY across mens-specific venues, and it is paired with a trim of the womens set down
# to the 25-30 that #665 actually asked for. Athletic is retried here through NON-NSFW venues only;
# r/gymfits is deliberately absent (sub_over18 true — see the commit message on e8c86a5a).
BUCKETS_PASS3: list[tuple[str, int, list[tuple[str, str]]]] = [
    ("m3_casual", 14, [("mensstreetwear", ""), ("malefashion", ""), ("streetwear", "mens fit")]),
    ("m3_smart", 12, [("navyblazer", ""), ("mensfashion", "outfit"), ("malefashionadvice", "outfit")]),
    (
        "m3_athletic",
        12,
        [
            ("athleisure", ""),
            ("malefashionadvice", "athleisure"),
            ("mensfashion", "gym outfit"),
            ("streetwear", "tracksuit"),
        ],
    ),
    ("m3_outerwear", 12, [("rawdenim", "fit"), ("techwear", "fit"), ("malefashionadvice", "coat")]),
    ("m3_fit", 10, [("malefashion", "fit check"), ("mensstreetwear", "fit check")]),
]

_IMG = re.compile(r"i\.redd\.it/[\w.]+\.(?:jpg|jpeg|png|webp)$", re.I)


def daemon(action: str, args: dict, session: str = "research") -> dict:
    """One daemon call, defensive about its own failure modes.

    An evaluate on a big JSON listing can exceed the timeout, and subprocess failures surface as an
    empty or absent stdout — the first version indexed that unconditionally and died with
    "'NoneType' object is not subscriptable", which says nothing about what actually went wrong.
    """
    body = json.dumps({"action": action, "args": args, "session": session})
    try:
        proc = subprocess.run(
            ["curl", "-s", "-X", "POST", DAEMON, "-H", "Content-Type: application/json", "--data-binary", "@-"],
            input=body,
            capture_output=True,
            text=True,
            # EXPLICIT UTF-8. text=True decodes with the LOCALE encoding, which is cp1252 on Windows,
            # and Reddit post titles are full of emoji — the run died on "Rare outdoor outfit check
            # <emoji>" with a UnicodeDecodeError mid-listing. Same family as the pre-existing
            # test_taste_identity failure: read_text()/text=True without an explicit encoding is a
            # Windows-only landmine that never fires in CI.
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "daemon call timed out"}
    out = proc.stdout or ""
    if not out.strip():
        return {"ok": False, "error": f"empty response (curl rc={proc.returncode}) {(proc.stderr or '')[:120]}"}
    try:
        return json.loads(out)
    except Exception:
        return {"ok": False, "error": f"unparseable: {out[:160]}"}


_FETCH_JS = r"""
(async () => {
  const res = await fetch(URL_HERE, {credentials: 'include'});
  if (!res.ok) return JSON.stringify({http_error: res.status});
  const j = await res.json();
  const rows = (j.data?.children || [])
    .map(c => c.data)
    .filter(d => d && !d.stickied && !d.over_18 && typeof d.url === 'string')
    .filter(d => /\.(jpg|jpeg|png|webp)$/i.test(d.url))
    .map(d => ({title: (d.title||'').trim(), url: d.url, permalink: d.permalink, sub: d.subreddit}));
  return JSON.stringify(rows);
})()
"""


def slugify(title: str, bucket: str, n: int) -> str:
    """A readable, traceable filename. Derived from the POST TITLE rather than from the image, because
    nothing has looked at the image yet and a slug that claims garment detail would be a guess."""
    s = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    s = "_".join([w for w in s.split("_") if w][:6]) or "outfit"
    return f"{bucket}_{s}_{n:02d}.jpg"[:80]


def listing_urls(sub: str, query: str) -> list[str]:
    """RELATIVE paths, deliberately. The fetch runs inside a tab parked on old.reddit.com, and an
    absolute https://www.reddit.com URL is CROSS-ORIGIN from there — Reddit sends no CORS headers,
    so the fetch dies as "TypeError: Failed to fetch" and every bucket reports zero results, which
    reads as "the search found nothing" rather than "the request never left the page". Measured:
    cross-origin fails, same-origin returns 5 of 5."""
    if query:
        q = query.replace(" ", "+")
        return [f"/r/{sub}/search.json?q={q}&restrict_sr=on&sort=top&t=year&limit=100"]
    return [
        f"/r/{sub}/top.json?t=month&limit=100",
        f"/r/{sub}/top.json?t=year&limit=100",
    ]


def collect(bucket: str, want: int, sources: list[tuple[str, str]], seen: set[str]) -> list[dict]:
    """Walk this bucket's searches until it has `want` candidates or the searches run out."""
    found: list[dict] = []
    for sub, query in sources:
        if len(found) >= want:
            break
        for url in listing_urls(sub, query):
            if len(found) >= want:
                break
            # ONE RETRY. The daemon intermittently returns an empty body on a large listing, and a
            # miss here costs a whole bucket SOURCE rather than one photo — the dry run lost
            # weddingattireapproval twice in a row that way, which reads as "the subreddit is empty".
            val, rows = None, []
            for attempt in range(4):
                r = daemon("evaluate", {"code": _FETCH_JS.replace("URL_HERE", json.dumps(url))})
                val = (r.get("data") or {}).get("value")
                if val:
                    try:
                        parsed = json.loads(val)
                    except Exception:
                        parsed = None
                    # REDDIT RATE-LIMITS, AND A 429 IS NOT AN EMPTY SUBREDDIT. Before this, a non-OK
                    # response fell through to `not a list -> []` and printed "0 image posts", so
                    # throttling looked exactly like a venue with no photos in it — the third time
                    # this session a failure has disguised itself as a plausible empty result.
                    if isinstance(parsed, dict) and parsed.get("http_error"):
                        wait = 15 * (attempt + 1)
                        print(
                            f"    {sub:18s} {query[:24]:26s} -> HTTP {parsed['http_error']} (rate limit), waiting {wait}s",
                            flush=True,
                        )
                        time.sleep(wait)
                        val = None
                        continue
                    rows = parsed if isinstance(parsed, list) else []
                    break
                time.sleep(5)
            if not val:
                print(f"    {sub:18s} {query[:28]:30s} -> NO RESPONSE: {r.get('error', r)}", flush=True)
                continue
            time.sleep(6)
            for row in rows:
                if len(found) >= want:
                    break
                if row["url"] in seen or not _IMG.search(row["url"]):
                    continue
                seen.add(row["url"])
                found.append({**row, "bucket": bucket})
            print(
                f"    {sub:18s} {query[:28]:30s} -> {len(rows):3d} image posts, bucket now {len(found)}/{want}",
                flush=True,
            )
    return found


def download(item: dict, name: str) -> int:
    dest = STAGING / name
    out = subprocess.run(
        ["curl", "-sL", "-A", "Mozilla/5.0", item["url"], "-o", str(dest)], capture_output=True, timeout=90
    )
    if out.returncode != 0 or not dest.exists():
        return 0
    b = dest.read_bytes()
    # A Reddit "removed" placeholder or an HTML error page is not a photo. Under 15KB or a
    # non-JPEG/PNG magic number means we stored something that is not an image, and a fixture set
    # with three HTML pages in it fails in a way that looks like a model problem.
    if len(b) < 15_000 or not (b[:2] == b"\xff\xd8" or b[:8].startswith(b"\x89PNG")):
        dest.unlink(missing_ok=True)
        return 0
    return len(b)


def upload_to_drive(files: list[Path]) -> int:
    from dotenv import load_dotenv
    from googleapiclient.http import MediaFileUpload

    load_dotenv(_BACKEND / ".env")
    from board_mcp import drive_images

    svc = drive_images._client()
    fid = drive_images.resolve_folder(DRIVE_FOLDER)
    ok = 0
    for f in files:
        try:
            media = MediaFileUpload(str(f), mimetype="image/jpeg", resumable=False)
            svc.files().create(body={"name": f.name, "parents": [fid]}, media_body=media, fields="id").execute()
            ok += 1
        except Exception as e:
            print(f"    upload FAILED {f.name}: {type(e).__name__}: {str(e)[:80]}", flush=True)
    return ok


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=100)
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pass2", action="store_true", help="mens-weighted gap-filling pass")
    ap.add_argument("--pass3", action="store_true", help="mens-only ratio-correction pass")
    args = ap.parse_args()

    st = daemon("navigate", {"url": "https://old.reddit.com/r/outfits/", "newTab": True})
    if not st.get("ok"):
        raise SystemExit(f"Kimi daemon not reachable or extension not connected: {st}")

    STAGING.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    picked: list[dict] = []

    buckets = BUCKETS_PASS3 if args.pass3 else (BUCKETS_PASS2 if args.pass2 else BUCKETS)
    # Dedupe against what pass 1 already took, by image URL.
    prior = json.loads(PROVENANCE.read_text(encoding="utf-8")) if PROVENANCE.exists() else {}
    seen |= {v.get("image_url") for v in prior.values() if isinstance(v, dict)}
    for bucket, want, sources in buckets:
        scaled = max(1, round(want * args.target / sum(w for _, w, _ in buckets)))
        print(f"\n[{bucket}] target {scaled}", flush=True)
        picked.extend(collect(bucket, scaled, sources, seen))

    print(f"\n{len(picked)} candidates found. Downloading...\n", flush=True)
    if args.dry_run:
        for p in picked[:20]:
            print(f"  {p['bucket']:18s} {p['title'][:56]}")
        print(f"\n(dry run — nothing downloaded) {len(picked)} candidates")
        return

    prov = json.loads(PROVENANCE.read_text(encoding="utf-8")) if PROVENANCE.exists() else {}
    kept: list[Path] = []
    counts: Counter = Counter()
    for i, item in enumerate(picked, start=1):
        name = slugify(item["title"], item["bucket"], i)
        size = download(item, name)
        if not size:
            print(f"  SKIP (not an image) {name}", flush=True)
            continue
        counts[item["bucket"]] += 1
        kept.append(STAGING / name)
        prov[name] = {
            "source": "https://old.reddit.com" + item["permalink"],
            "image_url": item["url"],
            "subreddit": item["sub"],
            "post_title": item["title"],
            "license": "Reddit user content — internal test fixture only, not redistributed. Founder ruling #667.",
            "captured": time.strftime("%Y-%m-%d"),
            "sourcing_bucket": item["bucket"],
            "bucket_is_a_trace_not_a_label": True,
        }
        print(f"  {name:62s} {size // 1024:>5}KB", flush=True)

    PROVENANCE.write_text(json.dumps(prov, indent=2), encoding="utf-8")

    print(f"\n=== DOWNLOADED {len(kept)} images -> {STAGING.relative_to(_BACKEND)} ===")
    for bucket, want, _ in buckets:
        print(f"  {bucket:20s} {counts[bucket]:3d}   (target ~{want})")
    print("\n  The bucket is WHICH SEARCH FOUND IT, not what the garment is. Nothing has looked at")
    print("  these images yet; the only labels that count are the blind founder rulings in Round 4.")

    if args.upload and kept:
        print(f"\nUploading {len(kept)} to Drive folder {DRIVE_FOLDER!r}...", flush=True)
        print(f"  uploaded {upload_to_drive(kept)} of {len(kept)}")


if __name__ == "__main__":
    main()
