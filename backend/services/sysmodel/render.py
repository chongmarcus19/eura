"""Render the model as ONE self-contained HTML file.

No external fetches — inline CSS and JS, data embedded as JSON. It has to open
from a file:// path on anyone's laptop with no server and no network, or it will
not get looked at, and a reference nobody opens is worse than no reference.

The visual language is fixed by the reviewed prototype (board #80) and is not
re-litigated here: card topology, liveness as a coloured LEFT border, one line
per card, everything else behind a click.
"""

from __future__ import annotations

import html
import json
import subprocess
import time
from pathlib import Path

LIVENESS = {
    "live": ("#22c55e", "live", "written and read on the production path"),
    "shipped": ("#a855f7", "shipped this week", "new since the last model"),
    "write_only": ("#f59e0b", "write-only", "written, never read — dead weight"),
    "phantom": ("#ef4444", "phantom", "read, nothing writes it"),
    "dead": ("#6b7280", "dead", "neither written nor read"),
    "interface": ("#3b82f6", "interface", "boundary only — guts out of scope"),
    "sim_only": ("#14b8a6", "sim only", "exercised by the harness, not by prod"),
    "opaque": ("#8b5cf6", "opaque", "runtime-built SQL — cannot be analysed"),
    "stale": ("#ec4899", "STALE", "declared file or column no longer exists"),
}

VIEWS = [
    ("overview", "Overview", "Every subsystem, every flow between them, and what does not connect."),
    ("coaching", "Coaching turn", "One turn, door to response."),
    ("memory", "Memory / taste", "Extraction to distillation to next-session read, plus conviction."),
    ("knowledge", "Knowledge layer", "Three arms: curated corpus, brand graph, Tavily."),
    ("mart", "Mart", "Interface only. The engine is Marcus's lane."),
]

VIEW_SUBSYSTEMS = {
    "coaching": ["api", "coaching"],
    "memory": ["memory"],
    "knowledge": ["knowledge"],
    "mart": ["mart"],
}


def _git(backend: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=backend, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def build_payload(static: dict, driven: dict, resolved: dict, findings: dict, conviction: dict, backend: Path) -> dict:
    # Only the counts travel into the page. The full 289-column dump was 500KB of
    # payload the renderer never reads — it ships beside the page as static.json
    # instead, where it is greppable and diffable.
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "commit": _git(backend, "rev-parse", "--short", "HEAD"),
        "branch": _git(backend, "rev-parse", "--abbrev-ref", "HEAD"),
        "static": {"counts": static["counts"]},
        "_sidecar": {
            "columns": static["columns"],
            "schema": static["schema"],
            "functions": static["functions"],
            "fresh_db_tables": static.get("fresh_db_tables", []),
            "unreachable_tables": static.get("unreachable_tables", {}),
        },
        "driven": driven,
        "topology": resolved,
        "findings": findings,
        "conviction": conviction,
        "liveness": {k: {"color": v[0], "label": v[1], "gloss": v[2]} for k, v in LIVENESS.items()},
        "views": VIEWS,
        "view_subsystems": VIEW_SUBSYSTEMS,
    }


_CSS = """
*,*::before,*::after{box-sizing:border-box}
:root{
  --bg:#0b0f17; --panel:#131926; --panel2:#1a2130; --line:#26304a;
  --ink:#e7ecf5; --muted:#93a0b8; --accent:#7dd3fc; --shadow:0 1px 3px rgba(0,0,0,.5);
}
:root[data-theme="light"]{
  --bg:#f6f8fc; --panel:#ffffff; --panel2:#eef2f9; --line:#d6dEEb;
  --ink:#101728; --muted:#5b6880; --accent:#0369a1; --shadow:0 1px 3px rgba(16,23,40,.10);
}
@media (prefers-color-scheme: light){
  :root:not([data-theme="dark"]){
    --bg:#f6f8fc; --panel:#ffffff; --panel2:#eef2f9; --line:#d6deeb;
    --ink:#101728; --muted:#5b6880; --accent:#0369a1; --shadow:0 1px 3px rgba(16,23,40,.10);
  }
}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.55 ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em}
.wrap{max-width:1240px;margin:0 auto;padding:24px 20px 80px}
header.top{display:flex;flex-wrap:wrap;gap:12px;align-items:baseline;justify-content:space-between;
  border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:18px}
h1{font-size:21px;margin:0;letter-spacing:-.01em}
.sub{color:var(--muted);font-size:13px}
.warn{background:var(--panel2);border:1px solid var(--line);border-left:3px solid #f59e0b;
  padding:10px 14px;border-radius:8px;margin:14px 0;font-size:13.5px;color:var(--muted)}
.warn b{color:var(--ink)}
nav.tabs{display:flex;flex-wrap:wrap;gap:6px;margin:18px 0 8px}
nav.tabs button{background:var(--panel);color:var(--muted);border:1px solid var(--line);
  padding:8px 14px;border-radius:8px;cursor:pointer;font-size:13.5px;font-weight:500}
nav.tabs button:hover{color:var(--ink)}
nav.tabs button[aria-selected="true"]{background:var(--panel2);color:var(--ink);border-color:var(--accent)}
.viewnote{color:var(--muted);font-size:13.5px;margin:6px 0 20px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:10px 0 22px;font-size:12.5px;color:var(--muted)}
.legend span{display:flex;align-items:center;gap:6px}
.swatch{width:10px;height:10px;border-radius:2px;display:inline-block}
section.container{background:var(--panel);border:1px solid var(--line);border-radius:12px;
  padding:16px;margin-bottom:18px}
section.container>h2{margin:0 0 2px;font-size:15px;letter-spacing:.02em;text-transform:uppercase}
section.container>p.blurb{margin:0 0 14px;color:var(--muted);font-size:13px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px}
.card{background:var(--panel2);border:1px solid var(--line);border-left:4px solid var(--lv,#6b7280);
  border-radius:8px;padding:11px 13px;cursor:pointer;text-align:left;width:100%;
  color:inherit;font:inherit;box-shadow:var(--shadow)}
.card:hover{border-color:var(--accent);border-left-color:var(--lv,#6b7280)}
.card:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.card .nm{font-weight:600;font-size:14px;display:flex;justify-content:space-between;gap:8px;align-items:center}
.card .note{color:var(--muted);font-size:12.5px;margin-top:3px}
.pill{font-size:10px;text-transform:uppercase;letter-spacing:.06em;padding:2px 6px;
  border-radius:4px;background:rgba(125,211,252,.12);color:var(--muted);white-space:nowrap;font-weight:600}
.pill.run{background:rgba(34,197,94,.15);color:#22c55e}
table.flows{width:100%;border-collapse:collapse;font-size:13px}
table.flows th{text-align:left;color:var(--muted);font-weight:600;font-size:11px;
  text-transform:uppercase;letter-spacing:.05em;padding:6px 8px;border-bottom:1px solid var(--line)}
table.flows td{padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
table.flows tr:last-child td{border-bottom:0}
.scroll{overflow-x:auto}
.route{white-space:nowrap;color:var(--muted)}
.route b{color:var(--ink)}
.finding{border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin-bottom:10px;
  background:var(--panel2)}
.finding.derived-static{border-left:4px solid #22c55e}
.finding.derived-driven{border-left:4px solid #7dd3fc}
.finding.asserted{border-left:4px solid #f59e0b;border-style:dashed;border-left-style:solid}
.finding h4{margin:0 0 5px;font-size:14px}
.finding p{margin:0;color:var(--muted);font-size:13px}
.finding .ev{margin-top:7px;color:var(--muted);font-size:11.5px}
.tag{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;
  padding:2px 7px;border-radius:4px;margin-right:8px;vertical-align:1px}
.tag.derived-static{background:rgba(34,197,94,.16);color:#22c55e}
.tag.derived-driven{background:rgba(125,211,252,.16);color:#7dd3fc}
.tag.asserted{background:rgba(245,158,11,.16);color:#f59e0b}
.classnote{color:var(--muted);font-size:12.5px;margin:0 0 12px}
.callout{background:var(--panel2);border:1px solid var(--line);border-left:4px solid #a855f7;
  border-radius:10px;padding:16px;margin-bottom:18px}
.callout h3{margin:0 0 4px;font-size:15px}
table.grid{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:12px}
table.grid th,table.grid td{padding:6px 9px;border-bottom:1px solid var(--line);text-align:left}
table.grid th{color:var(--muted);font-size:10.5px;text-transform:uppercase;letter-spacing:.05em}
tr.asym{background:rgba(168,85,247,.10)}
.tier-high{color:#22c55e;font-weight:600}
.tier-medium{color:#f59e0b;font-weight:600}
.tier-low,.tier-dropped{color:var(--muted)}
dialog{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:12px;
  max-width:680px;width:calc(100% - 40px);padding:0}
dialog::backdrop{background:rgba(0,0,0,.6)}
.dlg-head{padding:16px 18px 10px;border-bottom:1px solid var(--line);display:flex;
  justify-content:space-between;align-items:flex-start;gap:12px}
.dlg-head h3{margin:0;font-size:16px}
.dlg-body{padding:14px 18px 20px;max-height:65vh;overflow:auto}
.dlg-body h5{margin:14px 0 5px;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
.dlg-body ul{margin:0;padding-left:18px;font-size:13px}
.dlg-body li{margin:3px 0}
.close{background:none;border:1px solid var(--line);color:var(--muted);border-radius:6px;
  cursor:pointer;padding:3px 9px;font-size:16px;line-height:1.2}
.empty{color:var(--muted);font-size:13px;font-style:italic}
.hyp{border:1px solid var(--line);border-radius:8px;padding:11px 14px;margin-bottom:9px;background:var(--panel2)}
.hyp h4{margin:0 0 4px;font-size:13.5px;font-weight:600}
.hyp p{margin:0;color:var(--muted);font-size:12.5px}
.verdict{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.06em;padding:2px 7px;
  border-radius:4px;margin-right:8px;vertical-align:1px}
.v-REFUTED{background:rgba(239,68,68,.16);color:#ef4444}
.v-CONFIRMED{background:rgba(34,197,94,.16);color:#22c55e}
.v-REFINED,.v-PARTLY{background:rgba(168,85,247,.16);color:#a855f7}
.v-UNRESOLVED{background:rgba(148,163,184,.16);color:var(--muted)}
.themebtn{background:var(--panel);border:1px solid var(--line);color:var(--muted);
  border-radius:6px;padding:5px 10px;cursor:pointer;font-size:12px}
"""

_JS = r"""
const M = JSON.parse(document.getElementById('model').textContent);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const nodeByKey = Object.fromEntries(M.topology.nodes.map(n => [n.key, n]));
const lv = k => M.liveness[k] || M.liveness.dead;

function cardHTML(n){
  const l = lv(n.liveness);
  const run = n.exercised ? '<span class="pill run">exercised</span>'
            : (n.stage ? '<span class="pill">not on this arc</span>' : '');
  return `<button class="card" style="--lv:${l.color}" data-node="${esc(n.key)}">
    <span class="nm"><span>${esc(n.name)}</span>${run}</span>
    <span class="note">${esc(n.note)}</span>
  </button>`;
}

function containerHTML(subKey, nodes){
  const meta = M.topology.subsystems[subKey] || {title: subKey, blurb: ''};
  if(!nodes.length) return '';
  return `<section class="container">
    <h2>${esc(meta.title)}</h2>
    <p class="blurb">${esc(meta.blurb)}</p>
    <div class="cards">${nodes.map(cardHTML).join('')}</div>
  </section>`;
}

function flowsTable(flows, caption){
  if(!flows.length) return '';
  const rows = flows.map(f => {
    const s = nodeByKey[f.src], d = nodeByKey[f.dst];
    const tag = f.prod_only ? ' <span class="pill">prod only</span>' : '';
    return `<tr>
      <td class="route"><b>${esc(s?s.name:f.src)}</b> &rarr; <b>${esc(d?d.name:f.dst)}</b>${tag}</td>
      <td>${esc(f.label)}</td>
    </tr>`;
  }).join('');
  return `<section class="container"><h2>${esc(caption)}</h2>
    <p class="blurb">Every flow says what moves. An arrow on its own is a decoration.</p>
    <div class="scroll"><table class="flows"><thead><tr><th>Route</th><th>What actually moves</th></tr></thead>
    <tbody>${rows}</tbody></table></div></section>`;
}

function findingHTML(f){
  const label = {'derived-static':'derived · static','derived-driven':'derived · driven','asserted':'asserted'}[f.class];
  const own = f.class === 'asserted'
    ? `<p class="ev">Owner: <b>${esc(f.owner)}</b> · dated ${esc(f.dated)} · ${esc(f.why_not_derivable)}</p>` : '';
  const ev = (f.evidence && f.evidence.length)
    ? `<p class="ev mono">${f.evidence.map(esc).join(' · ')}</p>` : '';
  return `<div class="finding ${f.class}">
    <h4><span class="tag ${f.class}">${label}</span>${esc(f.title)}</h4>
    <p>${esc(f.detail)}</p>${ev}${own}</div>`;
}

function hypothesesSection(){
  const H = M.topology.hypotheses || [];
  if(!H.length) return '';
  const items = H.map(h => {
    const cls = 'v-' + h.verdict.split(' ')[0];
    return `<div class="hyp">
      <h4><span class="verdict ${cls}">${esc(h.verdict)}</span>${esc(h.claim)}</h4>
      <p>${esc(h.evidence)}</p>
      <p class="ev" style="margin-top:5px;font-size:11.5px">checked by: ${esc(h.method)}</p>
    </div>`;
  }).join('');
  return `<section class="container"><h2>The prototype's five gaps, re-checked</h2>
    <p class="classnote">The prototype was hand-drawn from docs and board messages and was flagged
      as possibly stale, so its gaps are treated as claims to verify, not as content. Each verdict
      is recomputed from the collectors on every run.</p>
    ${items}</section>`;
}

function findingsSection(){
  const F = M.findings;
  const block = (title, note, items) => `<section class="container"><h2>${title}</h2>
    <p class="classnote">${note}</p>
    ${items.length ? items.map(findingHTML).join('') : '<p class="empty">None.</p>'}</section>`;
  return block('Derived — static',
      'Machine-found by walking the code on this commit. Regenerates. No human in the loop.',
      F.derived_static)
    + block('Derived — driven',
      'Observed in a captured run. True of that run: an absence here is never evidence an edge is dead.',
      F.derived_driven)
    + block('Asserted — human judgement',
      'Design-level open loops. Nothing exists in the code to analyse, so no analyser produces these. '
      + 'Dated and owned so they can be challenged.',
      F.asserted);
}

function convictionCallout(){
  const C = M.conviction;
  const tiers = C.tiers.map(t =>
    `<tr><td class="tier-${t.tier}">${esc(t.tier)}</td><td class="mono">${esc(t.range)}</td><td>${esc(t.meaning)}</td></tr>`).join('');
  const rows = C.matrix.map(r => `<tr class="${r.asymmetric?'asym':''}">
      <td class="mono">${esc(r.source)}</td><td>${r.mentions}</td>
      <td class="mono">${r.avoid_confidence}</td><td class="tier-${r.avoid_tier}">${esc(r.avoid_tier)}</td>
      <td class="mono">${r.positive_confidence}</td><td class="tier-${r.positive_tier}">${esc(r.positive_tier)}</td>
      <td>${r.asymmetric?'yes':''}</td></tr>`).join('');
  return `<div class="callout">
    <h3>Conviction — how strongly Eura holds a taste term</h3>
    <p class="blurb">A term is not simply known or unknown. It earns its way up by being repeated,
      and the tier decides the language she uses. Both tables below are COMPUTED by running
      <span class="mono">services/taste/confidence.py</span>, not transcribed — retune the thresholds
      and this callout changes with them.</p>
    <table class="grid"><thead><tr><th>Tier</th><th>Range</th><th>What she does</th></tr></thead>
      <tbody>${tiers}</tbody></table>
    <h5 style="margin-top:16px">The asymmetry</h5>
    <p class="blurb">${esc(C.asymmetry.summary)}</p>
    <div class="scroll"><table class="grid">
      <thead><tr><th>Source</th><th>Mentions</th><th>Avoid conf</th><th>Avoid tier</th>
        <th>Positive conf</th><th>Positive tier</th><th>Differs</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    <p class="ev" style="color:var(--muted);font-size:12px;margin-top:10px">
      Floor applies to: <span class="mono">${C.floor_sources.map(esc).join(', ')}</span></p>
  </div>`;
}

function costSection(){
  const st = M.driven.stages || [];
  if(!st.length) return '';
  const rows = st.map(s => `<tr>
      <td class="mono">${esc(s.stage)}</td><td>${s.hits}</td>
      <td>${s.latency_ms_median ?? '—'}</td><td>${s.latency_ms_max ?? '—'}</td>
      <td>${Object.entries(s.drop_reasons||{}).map(([k,v])=>esc(k)+' x'+v).join(', ') || '—'}</td>
    </tr>`).join('');
  return `<section class="container"><h2>Cost &amp; loss — from the driven arc</h2>
    <p class="blurb">${M.driven.turn_count} turns across ${(M.driven.sessions||[]).length} sessions,
      user <span class="mono">${esc(M.driven.user_id)}</span>. Latency in ms.</p>
    <div class="scroll"><table class="grid">
      <thead><tr><th>Stage</th><th>Hits</th><th>Median</th><th>Max</th><th>Drop reasons</th></tr></thead>
      <tbody>${rows}</tbody></table></div></section>`;
}

function render(view){
  const el = document.getElementById('view');
  const N = M.topology.nodes, FL = M.topology.flows;
  let html = '';
  if(view === 'overview'){
    const order = ['api','coaching','memory','knowledge','camera_cv','mart'];
    html += order.map(s => containerHTML(s, N.filter(n => n.subsystem === s))).join('');
    html += flowsTable(FL.filter(f => f.cross_subsystem), 'Cross-subsystem flows');
    html += hypothesesSection();
    html += findingsSection();
  } else if(view === 'memory'){
    html += convictionCallout();
    html += containerHTML('memory', N.filter(n => n.subsystem === 'memory'));
    html += flowsTable(FL.filter(f => f.src_subsystem === 'memory' || f.dst_subsystem === 'memory'),
                       'Flows in and out of memory');
  } else {
    const subs = M.view_subsystems[view] || [];
    html += subs.map(s => containerHTML(s, N.filter(n => n.subsystem === s))).join('');
    html += flowsTable(FL.filter(f => subs.includes(f.src_subsystem) || subs.includes(f.dst_subsystem)),
                       'Flows touching this subsystem');
    if(view === 'coaching') html += costSection();
    if(view === 'mart'){
      html += `<section class="container"><h2>Scope</h2><p class="blurb">
        Mart is drawn as an interface: what crosses the boundary, not how the engine works.
        Per board #52 the engine is Marcus's lane, so the model deliberately stops at the edge.
      </p></section>`;
    }
  }
  el.innerHTML = html;
  document.querySelectorAll('nav.tabs button').forEach(b =>
    b.setAttribute('aria-selected', String(b.dataset.view === view)));
  document.getElementById('viewnote').textContent =
    (M.views.find(v => v[0] === view) || [,, ''])[2];
}

function openNode(key){
  const n = nodeByKey[key]; if(!n) return;
  const l = lv(n.liveness);
  const list = (items, empty) => items.length
    ? `<ul>${items.join('')}</ul>` : `<p class="empty">${empty}</p>`;
  const cols = n.columns.map(c => {
    const cl = lv(c.verdict);
    const star = c.star_only_in && c.star_only_in.length
      ? ` — SELECT *-ed into ${esc(c.star_only_in.join(', '))} without ever being keyed` : '';
    return `<li><span class="mono">${esc(c.key)}</span> — <b style="color:${cl.color}">${esc(cl.label)}</b>;
      written by ${esc(c.written_by.join(', ')||'nothing')}, read by ${esc(c.read_by.join(', ')||'nothing')}${star}</li>`;
  });
  const fns = n.functions.map(f => {
    const fl = lv(f.verdict === 'orphan' ? 'dead' : 'live');
    return `<li><span class="mono">${esc(f.key)}</span> — <b style="color:${fl.color}">${esc(f.verdict)}</b></li>`;
  });
  const files = n.files.map(f => {
    const miss = n.missing_files.includes(f) ? ' <b style="color:#ec4899">MISSING</b>' : '';
    return `<li><span class="mono">${esc(f)}</span>${miss}</li>`;
  });
  const stage = n.stage_facts
    ? `<h5>Observed in the driven arc</h5><ul>
        <li>stage <span class="mono">${esc(n.stage)}</span> fired ${n.stage_facts.hits}x</li>
        <li>latency median ${n.stage_facts.latency_ms_median ?? '—'}ms, max ${n.stage_facts.latency_ms_max ?? '—'}ms</li>
        <li>drop reasons: ${Object.entries(n.stage_facts.drop_reasons||{}).map(([k,v])=>esc(k)+' x'+v).join(', ')||'none'}</li>
      </ul>`
    : (n.stage ? `<h5>Driven arc</h5><p class="empty">stage <span class="mono">${esc(n.stage)}</span>
        was not exercised on this arc. That is not evidence it is dead — see the static verdicts above.</p>` : '');

  document.getElementById('dlg-title').innerHTML =
    `${esc(n.name)} <span class="pill" style="color:${l.color}">${esc(l.label)}</span>`;
  document.getElementById('dlg-body').innerHTML =
    `<p class="blurb" style="color:var(--muted)">${esc(n.note)} &middot; ${esc(l.gloss)}</p>
     <h5>Files</h5>${list(files, 'none declared')}
     <h5>Columns</h5>${list(cols, 'this component owns no database columns')}
     <h5>Functions checked</h5>${list(fns, 'no specific functions pinned')}
     ${stage}`;
  document.getElementById('dlg').showModal();
}

document.addEventListener('click', e => {
  const card = e.target.closest('.card');
  if(card) openNode(card.dataset.node);
});
document.querySelectorAll('nav.tabs button').forEach(b =>
  b.addEventListener('click', () => render(b.dataset.view)));
document.getElementById('dlg-close').addEventListener('click', () =>
  document.getElementById('dlg').close());
// The DRIVEN half has no CI guard and cannot have one — it replays real LLM
// calls, so two honest runs differ and gating on it would only produce a flaky
// build. Static facts therefore stay current automatically while the captured
// arc can quietly become months old. Age it AT VIEW TIME, on the page, so that
// is visible without anyone running a tool to find out.
(function drivenAge(){
  const el = document.getElementById('drivenage');
  const started = M.driven && M.driven.started_at;
  if(!el) return;
  if(M.driven && M.driven.skipped){
    el.hidden = false;
    el.innerHTML = '<b>No driven arc in this build.</b> Everything here is static analysis. '
      + 'Cost, drop reasons and anything about what actually flowed are absent — not zero.';
    return;
  }
  if(!started) return;
  const days = (Date.now() - Date.parse(started)) / 86400000;
  if(!isFinite(days)) return;
  const when = days < 1 ? 'today' : days < 2 ? 'yesterday' : `${Math.round(days)} days ago`;
  el.hidden = false;
  el.style.borderLeftColor = days > 14 ? '#ef4444' : days > 7 ? '#f59e0b' : '#22c55e';
  el.innerHTML = `<b>Driven arc captured ${when}</b> (${esc(started)}), `
    + `${M.driven.turn_count} turns. The static half above is enforced by CI and is current with `
    + `the commit. This half is NOT — it replays real LLM calls, so it cannot be diffed against `
    + `the code, and it is only as true as its age.`
    + (days > 14 ? ' <b>Old enough to be treated as history rather than evidence — re-run it.</b>' : '');
})();

document.getElementById('themebtn').addEventListener('click', () => {
  const cur = document.documentElement.getAttribute('data-theme');
  const next = cur === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', next);
});
render('overview');
"""


def render_html(payload: dict) -> str:
    legend = "".join(
        f'<span><i class="swatch" style="background:{v["color"]}"></i>{html.escape(v["label"])}</span>'
        for v in payload["liveness"].values()
    )
    tabs = "".join(
        f'<button data-view="{k}" aria-selected="false">{html.escape(t)}</button>' for k, t, _ in payload["views"]
    )
    counts = payload["static"]["counts"]
    driven = payload["driven"]
    page = {k: v for k, v in payload.items() if k != "_sidecar"}
    data = json.dumps(page, separators=(",", ":")).replace("</", "<\\/")

    return f"""<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Eura system model</title>
<style>{_CSS}</style>
<div class="wrap">
<header class="top">
  <div>
    <h1>Eura system model</h1>
    <div class="sub">Generated {html.escape(payload["generated_at"])} from
      <span class="mono">{html.escape(payload["commit"])}</span>
      on <span class="mono">{html.escape(payload["branch"])}</span> &middot;
      {counts["files_parsed"]} files, {counts["tables"]} tables, {counts["columns"]} columns statically analysed &middot;
      {driven.get("turn_count", 0)} turns driven</div>
  </div>
  <button id="themebtn" class="themebtn">light / dark</button>
</header>

<div class="warn"><b>This file is generated. Do not hand-edit it.</b>
  Every claim here comes from an AST walk of the code at the commit above, or from a
  captured run against <span class="mono">{html.escape(str(driven.get("user_id", "")))}</span>.
  Anything that is neither is labelled <b>asserted</b> and carries an owner and a date.
  If it is wrong, fix the collector and regenerate &mdash; a hand-corrected diagram is just a
  document with better graphics, and this exists because the documents rotted.</div>

<div class="warn" id="drivenage" hidden></div>

<nav class="tabs">{tabs}</nav>
<p class="viewnote" id="viewnote"></p>
<div class="legend">{legend}</div>

<div id="view"></div>
</div>

<dialog id="dlg">
  <div class="dlg-head"><h3 id="dlg-title"></h3>
    <button class="close" id="dlg-close" aria-label="Close">&times;</button></div>
  <div class="dlg-body" id="dlg-body"></div>
</dialog>

<script id="model" type="application/json">{data}</script>
<script>{_JS}</script>
"""


def _slim_columns(columns: dict) -> dict:
    """Evidence without the bulk.

    This file is committed and regenerated, so it lands in every diff. The full
    ref objects were 711KB, most of it SELECT * reachability fanned out across
    every column of a 37-column table. Collapsing refs to `file:line` strings
    keeps every claim checkable while making the diff readable.
    """

    def refs(items: list[dict]) -> list[str]:
        return [f"{r['file']}:{r['line']}" for r in items]

    return {
        key: {
            "table": info["table"],
            "verdict": info["verdict"],
            "written_by": info["written_by"],
            "read_by": info["read_by"],
            "star_only_in": info["star_only_in"],
            "writers": refs(info["writers"]),
            "readers": refs(info["readers"]),
            "select_star": sorted({r["file"] for r in info["select_star"]}),
        }
        for key, info in columns.items()
    }


FUNCTIONS_FORMAT = "file::name -> verdict|layer|subsystem|line"


def _slim_functions(functions: dict) -> dict:
    """Reachability per function, encoded one row per line.

    2,376 functions as nested objects came to 491KB, in a file that is committed
    and regenerated on every code change — so it lands in every diff. Encoding
    each as a single pipe-delimited string halves that AND makes the diff
    readable: a function whose reachability changes is a one-line change instead
    of a reflowed block.

    The file and name are already in the key, and the decorator list only ever
    fed the verdict, so nothing checkable is lost.
    """
    return {
        key: f"{info['verdict']}|{info['layer']}|{info.get('subsystem') or ''}|{info['line']}"
        for key, info in sorted(functions.items())
    }


def write(payload: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    index = out_dir / "index.html"
    index.write_text(render_html(payload), encoding="utf-8")
    # The raw collector output ships beside the page so a finding can be checked
    # (or diffed between commits) without re-running anything.
    (out_dir / "static.json").write_text(
        json.dumps(
            {
                "counts": payload["static"]["counts"],
                "schema": payload["_sidecar"]["schema"],
                "columns": _slim_columns(payload["_sidecar"]["columns"]),
                # What a clean deploy builds, and what production queries but a
                # deploy never creates. Carried so a lookup can answer the
                # question that produced the Pinterest outage without re-running
                # the collector.
                "fresh_db_tables": payload["_sidecar"]["fresh_db_tables"],
                "unreachable_tables": payload["_sidecar"]["unreachable_tables"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    # Functions live in their own file: 2,376 rows would triple static.json and
    # bury the column verdicts, which are the part people actually read.
    (out_dir / "functions.json").write_text(
        json.dumps(
            {"_format": FUNCTIONS_FORMAT, **_slim_functions(payload["_sidecar"]["functions"])},
            indent=0,
        ),
        encoding="utf-8",
    )
    (out_dir / "findings.json").write_text(json.dumps(payload["findings"], indent=2), encoding="utf-8")
    # The driven capture as a FIRST-CLASS FILE, not just an blob inside the HTML.
    # It used to live only in index.html's embedded <script id="model">, which made
    # it un-diffable and — worse — impossible to carry forward across a static-only
    # regeneration without parsing the page back out. See generate.committed_driven.
    (out_dir / "driven.json").write_text(json.dumps(payload["driven"], indent=2), encoding="utf-8")
    return index
