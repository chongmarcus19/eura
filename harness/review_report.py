"""Render a review run as a self-contained HTML report.

WHAT THIS REPORT IS FOR, stated because it decides every layout choice below: a founder reads it
to judge whether Eura coached well and whether her READ of the photo was right. So the two things
that must sit together are the PERSONA'S OWN REACTION and HER REASONING about the same pixels.

That is not a hypothetical pairing. On the first live run the persona said "this coat's too loud
for me - love the texture but the fit's off, and the pants? way too wide", and Eura's read of the
same photo was "a strongly coherent piece-led tailored look" with `breaks: []` and disposition
`yes`. They flatly disagree, and the transcript ALONE cannot show that — her reasoning is in the
artifact, not in what she said. A report that rendered only the conversation would have hidden the
single most interesting thing in the run.

SELF-CONTAINED HTML WITH INLINE CSS, no external anything. That is what lets CD publish it as an
artifact in a chat, which is how these actually get read (board #766 established the flow after
Drive turned out to preview .html as source text rather than rendering it).

FLAGS ARE DESCRIPTIVE, NOT EVALUATIVE. v1 is ungraded by CD's ruling (#768), so a flag says "a
canned error was served" or "the verdict never went active", never "this coaching was bad". They
point a founder at the turns worth reading. A scorer that marked its own homework would be worse
than nothing, and harder to remove later than to leave out now.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

__all__ = ["build_report", "flags_for_run", "render_html"]

#: The canned strings Eura serves when something upstream failed. Detected so a report never
#: presents an error as coaching — from the transcript alone "I'm having a temporary hiccup" reads
#: like a turn, and the whole point is to notice it.
_CANNED = (
    "I'm having a temporary hiccup",
    "I can't see you right now",
    "That image is a bit old",
    "I don't have compatibility data",
    "Your closet is empty",
)

_STAGES = (
    ("perception", "OBSERVATION", "what she saw — garments, palette, framing. Taste-blind by design."),
    ("verdict_block", "THE READ", "what she made of it — direction, mechanics, what is carrying it."),
    ("situation_block", "THE ROOM", "whether it suits the occasion, and what she still needs to know."),
    ("fit_block", "THE TASTE / THE CALL", "what she would change, and how it lands against his taste."),
)


def _canned(text: str) -> str | None:
    for c in _CANNED:
        if c.lower() in (text or "").lower():
            return c
    return None


def flags_for_run(run: dict[str, Any]) -> list[dict[str, str]]:
    """Descriptive markers pointing at turns worth reading.

    Each is a fact about the run, not a judgement about the coaching. `level` only drives colour.
    """
    out: list[dict[str, str]] = []
    turns = run.get("turns") or []

    if not run.get("photo"):
        out.append({"level": "warn", "label": "no photo",
                    "detail": "text-only run — says nothing about her read of an image"})

    for t in turns:
        n = t.get("n")
        hit = _canned(t.get("eura") or "")
        if hit:
            out.append({"level": "bad", "label": f"turn {n}: canned response",
                        "detail": f"served {hit!r} rather than coaching — something upstream failed"})
        if t.get("photo") and not t.get("verdict"):
            out.append({"level": "bad", "label": f"turn {n}: no verdict",
                        "detail": "a photo was sent and no reasoning came back"})
        r = t.get("reasoned") or {}
        if t.get("verdict") and r.get("verdict_active") is False:
            out.append({"level": "warn", "label": f"turn {n}: verdict computed but not active",
                        "detail": f"disposition={r.get('verdict_disposition')!r} — the read exists "
                                  "but the coaching prompt reports the verdict section inactive"})
        leak = (t.get("build_loop") or {}).get("capability_leak")
        if leak:
            out.append({"level": "warn", "label": f"turn {n}: capability leak",
                        "detail": json.dumps(leak)[:160]})
    return out


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v))


def _render_value(v: Any) -> str:
    """Render a block field without pretending to understand its shape.

    Deliberately generic: these blocks carry strings, lists, and nested dicts of assessments, and a
    renderer that special-cased each key would silently DROP whatever it did not recognise — the
    failure a report can least afford, because a missing field looks identical to an empty one.
    """
    if v is None or v == [] or v == {}:
        return '<span class="nil">—</span>'
    if isinstance(v, str):
        return _esc(v)
    if isinstance(v, (int, float, bool)):
        return _esc(v)
    if isinstance(v, list):
        return "<ul>" + "".join(f"<li>{_render_value(i)}</li>" for i in v) + "</ul>"
    if isinstance(v, dict):
        rows = "".join(
            f'<div class="kv"><span class="k">{_esc(k)}</span>{_render_value(val)}</div>'
            for k, val in v.items()
        )
        return f'<div class="nest">{rows}</div>'
    return _esc(v)


def _render_stage(block: dict[str, Any] | None, title: str, blurb: str) -> str:
    if not block:
        return (f'<section class="stage empty"><h3>{_esc(title)}</h3>'
                f'<p class="blurb">{_esc(blurb)}</p><p class="nil">not present in this artifact</p></section>')
    rows = "".join(
        f'<div class="field"><div class="fname">{_esc(k)}</div>'
        f'<div class="fval">{_render_value(v)}</div></div>'
        for k, v in block.items()
    )
    return (f'<section class="stage"><h3>{_esc(title)}</h3>'
            f'<p class="blurb">{_esc(blurb)}</p>{rows}</section>')


def _render_turn(t: dict[str, Any]) -> str:
    n = t.get("n")
    said, eura = t.get("said") or "", t.get("eura") or ""
    photo = t.get("photo")
    hit = _canned(eura)

    head = f'<div class="tn">turn {_esc(n)}</div>'
    meta = f'<span class="pill">{_esc(t.get("intent") or "?")}</span>'
    if t.get("latency_ms") is not None:
        meta += f'<span class="pill dim">{_esc(t.get("latency_ms"))}ms</span>'
    if photo:
        meta += '<span class="pill photo">PHOTO</span>'

    parts = [f'<article class="turn{" haswarn" if hit else ""}">', f'<header>{head}{meta}</header>']

    if photo:
        link = photo.get("link") or ""
        name = _esc(photo.get("name"))
        shown = f'<a href="{_esc(link)}" target="_blank" rel="noopener">{name}</a>' if link else name
        parts.append(f'<div class="photoline">sent a photo: {shown} '
                     f'<span class="dimtext">[{_esc(photo.get("category"))}]</span></div>')

    parts.append(f'<div class="said"><span class="who">USER</span><p>{_esc(said)}</p></div>')
    cls = "eura canned" if hit else "eura"
    parts.append(f'<div class="{cls}"><span class="who">EURA</span><p>{_esc(eura)}</p></div>')
    if hit:
        parts.append('<div class="note">this is a canned failure string, not coaching</div>')

    verdict = t.get("verdict")
    if verdict:
        disp = ((verdict.get("derived") or {}).get("disposition")) or "?"
        active = (t.get("reasoned") or {}).get("verdict_active")
        badge = f'<span class="disp d-{_esc(disp)}">{_esc(disp)}</span>'
        act = ('<span class="pill bad">verdict_active FALSE</span>' if active is False
               else '<span class="pill ok">verdict_active true</span>')
        stages = "".join(_render_stage(verdict.get(key), title, blurb) for key, title, blurb in _STAGES)
        parts.append(
            '<details class="thinking" open><summary>How she thought about the image '
            f'{badge} {act}</summary>{stages}</details>'
        )
    parts.append("</article>")
    return "".join(parts)


def _phase_table(run: dict[str, Any]) -> str:
    rows: dict[str, dict[str, int]] = {}
    for t in run.get("turns") or []:
        for pr in ((t.get("verdict") or {}).get("phase_runs") or []):
            if not isinstance(pr, dict):
                continue
            r = rows.setdefault(str(pr.get("phase")), {"in": 0, "out": 0, "ms": 0})
            r["in"] += int(pr.get("tokens_in") or 0)
            r["out"] += int(pr.get("tokens_out") or 0)
            r["ms"] += int(pr.get("latency_ms") or 0)
    if not rows:
        return '<p class="nil">no phase runs recorded</p>'
    body = "".join(
        f"<tr><td>{_esc(k)}</td><td>{v['in']:,}</td><td>{v['out']:,}</td><td>{v['ms']:,}</td></tr>"
        for k, v in sorted(rows.items(), key=lambda kv: -kv[1]["in"])
    )
    tin = sum(v["in"] for v in rows.values())
    tout = sum(v["out"] for v in rows.values())
    return (
        "<table class='cost'><thead><tr><th>phase</th><th>tokens in</th><th>tokens out</th>"
        f"<th>ms</th></tr></thead><tbody>{body}</tbody>"
        f"<tfoot><tr><td>total</td><td>{tin:,}</td><td>{tout:,}</td><td></td></tr></tfoot></table>"
        "<p class='blurb'>Reasoner phases only. The coaching call and the narrator are not "
        "PhaseRuns, so the real bill for this run is higher than this table.</p>"
    )


_CSS = """
:root{--bg:#0e1116;--panel:#161b22;--line:#232a33;--fg:#e6edf3;--dim:#8b949e;
--ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#58a6ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
.wrap{max-width:960px;margin:0 auto;padding:32px 20px 80px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:36px 0 12px;color:var(--acc)}
h3{font-size:13px;letter-spacing:.08em;margin:0 0 2px;color:var(--acc)}
.sub{color:var(--dim);margin:0 0 24px}
.blurb{color:var(--dim);font-size:12px;margin:0 0 10px}
.flags{display:grid;gap:8px;margin:0 0 8px}
.flag{display:flex;gap:10px;align-items:flex-start;background:var(--panel);
border:1px solid var(--line);border-left-width:3px;border-radius:6px;padding:9px 12px}
.flag.bad{border-left-color:var(--bad)}.flag.warn{border-left-color:var(--warn)}
.flag .lb{font-weight:600;white-space:nowrap}.flag .dt{color:var(--dim);font-size:13px}
.turn{background:var(--panel);border:1px solid var(--line);border-radius:8px;
padding:14px 16px;margin:0 0 14px}
.turn.haswarn{border-color:#5b2a2a}
.turn header{display:flex;align-items:center;gap:8px;margin-bottom:10px;flex-wrap:wrap}
.tn{font-weight:700;font-size:13px;color:var(--dim);letter-spacing:.06em;text-transform:uppercase}
.pill{font-size:11px;padding:2px 8px;border-radius:99px;background:#1f2630;color:var(--dim);
border:1px solid var(--line)}
.pill.photo{color:var(--acc);border-color:#1f3a5f}.pill.ok{color:var(--ok)}
.pill.bad{color:var(--bad);border-color:#5b2a2a}.pill.dim{opacity:.7}
.photoline{font-size:13px;color:var(--acc);margin:0 0 10px}
.photoline a{color:var(--acc)}.dimtext{color:var(--dim)}
.said,.eura{display:flex;gap:10px;margin:0 0 8px}
.who{font-size:10px;font-weight:700;letter-spacing:.1em;color:var(--dim);
min-width:42px;padding-top:4px}
.said p,.eura p{margin:0;white-space:pre-wrap}
.eura.canned p{color:var(--bad)}
.note{font-size:12px;color:var(--bad);margin:4px 0 0 52px}
.thinking{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}
.thinking summary{cursor:pointer;font-size:12px;letter-spacing:.06em;color:var(--dim);
text-transform:uppercase;font-weight:700}
.disp{font-size:11px;padding:2px 9px;border-radius:99px;margin-left:6px;font-weight:700}
.d-yes{background:#12341f;color:var(--ok)}.d-almost{background:#3a2f10;color:var(--warn)}
.d-no{background:#3d1a1a;color:var(--bad)}
.stage{margin:14px 0 0;padding:12px;background:#11161d;border:1px solid var(--line);border-radius:6px}
.stage.empty{opacity:.55}
.field{display:grid;grid-template-columns:180px 1fr;gap:12px;padding:5px 0;
border-top:1px solid var(--line)}
.field:first-of-type{border-top:none}
.fname{color:var(--dim);font-size:12px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.fval{min-width:0;overflow-wrap:anywhere}
.fval ul{margin:0;padding-left:18px}
.nest{display:grid;gap:3px}
.kv{display:grid;grid-template-columns:150px 1fr;gap:10px}
.kv .k{color:var(--dim);font-size:12px;font-family:ui-monospace,Menlo,monospace}
.nil{color:#4d5560}
table.cost{width:100%;border-collapse:collapse;font-size:13px}
table.cost th,table.cost td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line)}
table.cost th{color:var(--dim);font-weight:600;font-size:12px}
table.cost tfoot td{font-weight:700}
table.cost td:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}
@media(max-width:640px){.field,.kv{grid-template-columns:1fr}}
"""


def render_html(run: dict[str, Any]) -> str:
    flags = flags_for_run(run)
    photo = run.get("photo") or {}
    # A NAME, not a caption. This sits in a gallery beside every other artifact CD publishes, so
    # "Eura review" alone would be indistinguishable from the next one; the persona is the half
    # that identifies it.
    persona = str(run.get("persona_id") or "unknown").replace("_", " ").title()
    title = f"{persona} Coaching Review"

    fl = "".join(
        f'<div class="flag {_esc(f["level"])}"><span class="lb">{_esc(f["label"])}</span>'
        f'<span class="dt">{_esc(f["detail"])}</span></div>' for f in flags
    ) or '<div class="flag"><span class="dt">nothing flagged</span></div>'

    turns = "".join(_render_turn(t) for t in (run.get("turns") or []))
    notes = "".join(f"<li>{_esc(n)}</li>" for n in (run.get("notes") or []))
    errs = "".join(f"<li>{_esc(e)}</li>" for e in (run.get("errors") or []))

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(title)}</title><style>{_CSS}</style></head><body><div class="wrap">
<h1>{_esc(title)}</h1>
<p class="sub">{_esc(run.get('closet', '?'))} closet &middot; {len(run.get('turns') or [])} turns
&middot; photo: {_esc(photo.get('name') or 'none')}</p>

<h2>Flags</h2>
<p class="blurb">Descriptive, not a score. These point at turns worth reading.</p>
<div class="flags">{fl}</div>

<h2>The conversation, and what she thought</h2>
{turns}

<h2>Cost</h2>
{_phase_table(run)}

{'<h2>Notes</h2><ul>' + notes + '</ul>' if notes else ''}
{'<h2>Errors</h2><ul>' + errs + '</ul>' if errs else ''}
</div></body></html>"""


def build_report(run_path: Path, out_path: Path | None = None) -> Path:
    """Render `run.json` to HTML beside it (or at `out_path`)."""
    run = json.loads(Path(run_path).read_text(encoding="utf-8"))
    dest = Path(out_path) if out_path else Path(run_path).with_name("report.html")
    dest.write_text(render_html(run), encoding="utf-8")
    return dest


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Render a review run as HTML.")
    ap.add_argument("run_json")
    ap.add_argument("--out")
    a = ap.parse_args()
    print(build_report(Path(a.run_json), Path(a.out) if a.out else None))


if __name__ == "__main__":
    main()
