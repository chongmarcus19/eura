"""Render a sandbox user's blended feed as a human-viewable HTML picture-board (CD #294 follow-up).

The sandbox verbs return JSON; this turns a persisted feed into something you LOOK at — each
person's Feed B (2 looks + ~7 standalone) as a board, with the taste header, the reaction/activity
panel, the saved shelf, and the last drop's delta. Self-contained: one inline template, no external
CSS/JS, images baked as data: URIs (or placeholder tiles offline). The HTML string build is PURE
(offline-testable); only image baking touches the network, and it's injected + optional.

Reuses the feed dict shape `build_blended_feed` returns (top-level `looks` = resolved containers,
`items` = standalone) — the same shape the mart_surface report renders, kept decoupled here so the
sandbox has its own offline-testable renderer and never imports the mart MCP server.
"""

from __future__ import annotations

import datetime
import html as _html
from collections.abc import Callable
from pathlib import Path
from typing import Any

# Where sandbox boards are written (a sibling of the buildloop/simloop eval trees).
DEFAULT_REPORT_DIR = Path(__file__).resolve().parents[3] / "evals" / "sandbox"

FetchFn = Callable[[str], "tuple[bytes, str] | None"]


# --------------------------------------------------------------------------- #
# Image baking (network — injected + optional)                                #
# --------------------------------------------------------------------------- #
def _default_fetch() -> FetchFn:
    """The live image fetcher: fetch + downscale to a small data: URI (reuses the mart preview
    helpers). Imported lazily so this module stays import-light + keyless for offline tests."""
    import base64

    from services.mart.harness.preview import downscale_image, fetch_image_bytes

    def fetch(url: str):
        got = fetch_image_bytes(url)
        if not got:
            return None
        small = downscale_image(got[0], max_px=280, quality=60) or got
        return base64.b64encode(small[0]).decode("ascii"), small[1]

    return fetch


def bake_images(items: list[dict[str, Any]], fetch_fn: FetchFn) -> int:
    """Mutate each item, adding `image_b64` (a data: URI) fetched from its `image_url`. Returns the
    count baked. A fetch miss leaves the item without an image (the render shows a placeholder tile)."""
    baked = 0
    for it in items:
        if it.get("image_b64") or not it.get("image_url"):
            continue
        got = fetch_fn(it["image_url"])
        if got:
            b64, fmt = got
            it["image_b64"] = f"data:image/{fmt};base64,{b64}"
            baked += 1
    return baked


# --------------------------------------------------------------------------- #
# Pure HTML build                                                             #
# --------------------------------------------------------------------------- #
def _e(v: Any) -> str:
    return _html.escape(str(v if v is not None else ""))


def _card(it: dict[str, Any], *, label: str = "") -> str:
    img = it.get("image_b64")
    tile = f"<img src='{img}' alt=''>" if img else "<div class='ph'></div>"
    price = it.get("price") or "?"
    brand = it.get("brand") or "?"
    link = _e(it.get("url") or it.get("product_url") or "#")
    lab = f"<span class='slot'>{_e(label)}</span> " if label else ""
    return (
        f"<a class='card' href='{link}' target='_blank' rel='noopener'>{tile}"
        f"<div class='ct'>{lab}<b>{_e(it.get('title'))}</b>"
        f"<div class='cm'>{_e(brand)} · {_e(price)}</div></div></a>"
    )


def _look_section(le: dict[str, Any]) -> str:
    cards = "".join(_card(it, label=it.get("slot") or "") for it in (le.get("items") or []))
    sub = (
        f"{_e(le.get('taste_lane'))} · palette {_e(le.get('palette'))} · "
        f"coherence {_e(le.get('set_coherence'))} · {_e(le.get('covered'))}/{_e(le.get('role_total'))} roles"
    )
    pov = f"<div class='pov'>{_e(le.get('eura_pov'))}</div>" if le.get("eura_pov") else ""
    return (
        f"<section class='look'><h3>👔 {_e(le.get('name') or le.get('look_id'))}</h3>"
        f"<div class='sub'>{sub}</div>{pov}<div class='grid'>{cards}</div></section>"
    )


def _activity(history: list[dict[str, Any]] | None) -> str:
    if not history:
        return ""
    glyph = {"positive": "👍 liked", "negative": "👎 not my style", "interest": "👁 opened", "drop": "🔄 drop"}
    rows: list[str] = []
    for h in history[-12:]:
        kind = str(h.get("kind") or "feedback")
        act = str(h.get("message") or "") if kind == "feedback" else f"{glyph.get(kind, kind)}: {h.get('ref') or ''}"
        extra = ""
        if h.get("delta"):
            d = h["delta"]
            new = ", ".join(k[1] for k in d.get("new_items", []) if len(k) > 1) or "—"
            extra = f"<div class='dl'>kept {_e(d.get('kept'))} · new {_e(d.get('new'))} ({_e(new)}) · dropped {_e(d.get('dropped'))}</div>"
        reply = f"<div class='rep'>{_e(h.get('reply'))}</div>" if h.get("reply") else ""
        rows.append(f"<div class='turn'><div class='act'>{_e(act)}</div>{reply}{extra}</div>")
    return f"<section class='activity'><h3>Activity</h3>{''.join(rows)}</section>"


_STYLE = """
*{box-sizing:border-box} body{margin:0;font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;color:#1a1a1a;background:#faf9f7}
.wrap{max-width:1040px;margin:0 auto;padding:28px 20px 64px}
header{border-bottom:1px solid #e6e2db;padding-bottom:16px;margin-bottom:22px}
h1{font-size:24px;margin:0 0 4px} .meta{color:#6b6459;font-size:13px}
.taste{margin:8px 0 2px;font-size:15px} .owns{color:#6b6459;font-size:13px}
.summary{margin-top:10px;font-size:13px;color:#8a8175}
h3{font-size:15px;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em;color:#4a453d}
section{margin:22px 0} .sub{color:#6b6459;font-size:13px;margin:-4px 0 10px} .pov{font-size:13px;color:#555;margin:0 0 12px;font-style:italic}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px}
.card{display:block;text-decoration:none;color:inherit;border:1px solid #e6e2db;border-radius:10px;overflow:hidden;background:#fff}
.card img,.ph{width:100%;height:200px;object-fit:cover;display:block} .ph{background:#f1eee9}
.ct{padding:9px 11px} .ct b{font-weight:600;font-size:14px} .cm{color:#8a8175;font-size:12px;margin-top:3px}
.slot{display:inline-block;background:#efe9df;border-radius:4px;padding:1px 6px;font-size:11px;color:#6b6459;margin-right:4px}
.look{background:#fff;border:1px solid #eae5dd;border-radius:12px;padding:16px}
.activity{background:#fff;border:1px solid #eae5dd;border-radius:12px;padding:16px}
.turn{border-left:3px solid #d9d2c6;padding:4px 0 4px 12px;margin:8px 0} .act{font-weight:600;font-size:13px}
.rep{color:#6b6459;font-size:13px} .dl{color:#8a8175;font-size:12px;margin-top:2px}
.saved{font-size:13px;color:#6b6459}
"""


def render_feed_html(
    feed: dict[str, Any],
    *,
    who: str = "user",
    variant: str | None = None,
    taste: str | None = None,
    owns: list[str] | None = None,
    history: list[dict[str, Any]] | None = None,
    saved: list[dict[str, Any]] | None = None,
) -> str:
    """Render a persisted blended feed to a self-contained HTML board. PURE — bake images into the
    feed's items FIRST (via `bake_images`) if you want pictures; otherwise placeholder tiles show."""
    looks_html = "".join(_look_section(le) for le in (feed.get("looks") or []))
    standalone = feed.get("items") or []
    std_html = (
        f"<section><h3>Pieces</h3><div class='grid'>{''.join(_card(it) for it in standalone)}</div></section>"
        if standalone
        else ""
    )
    saved_html = (
        f"<section class='saved'><h3>Saved shelf</h3>{_e(', '.join(s.get('title') or s.get('name') or '' for s in (saved or [])) or '—')}</section>"
        if saved
        else ""
    )
    summary = (
        f"ratio {_e(feed.get('ratio'))} · {_e(feed.get('looks_included'))} looks + "
        f"{_e(feed.get('standalone_included'))} pieces · size {_e(feed.get('size'))}"
        + (" · <b>thin</b>" if feed.get("thin") else "")
        + (f" · looks_short {_e(feed.get('looks_short'))}" if feed.get("looks_short") else "")
    )
    owns_line = f"<div class='owns'>owns: {_e(', '.join(owns))}</div>" if owns else ""
    vlabel = f" · <span class='meta'>{_e(variant)}</span>" if variant else ""
    return (
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Eura sandbox — {_e(who)}</title><style>{_STYLE}</style></head><body><div class='wrap'>"
        f"<header><h1>{_e(who)}{vlabel}</h1>"
        f"<div class='taste'>{_e(taste) or '<span class=meta>no taste yet — eliciting</span>'}</div>{owns_line}"
        f"<div class='summary'>{summary}</div></header>"
        f"{_activity(history)}{looks_html}{std_html}{saved_html}"
        f"</div></body></html>"
    )


def write_feed_report(html: str, slug: str, *, out_dir: str | Path | None = None) -> str:
    """Write the board to `evals/sandbox/feed_<slug>_<ts>.html` (or `out_dir`) and return the path."""
    d = Path(out_dir) if out_dir is not None else DEFAULT_REPORT_DIR
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = d / f"feed_{slug}_{ts}.html"
    path.write_text(html, encoding="utf-8")
    return str(path)
