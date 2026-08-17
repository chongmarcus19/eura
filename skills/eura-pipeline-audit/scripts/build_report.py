#!/usr/bin/env python3
"""Score differentiation and emit the audit report.

The flags are deliberately arithmetic — text similarity, no LLM — so the same
run always produces the same colors. A model-graded report would be more
nuanced and less trustworthy: the founders need to know that a red today and a
red last week mean the same thing.

Usage:
    python build_report.py --run run.json --state state.json \
        --out audit_2026-08-12.html --state-out state_updated.json

    python build_report.py --run run.json --checkpoint   # progress only, no HTML

run.json schema — see RUN_SCHEMA below.
"""

import argparse
import ast
import html
import json
import re
import sys
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

# scripts/ -> the skill root, so references/ resolves whichever surface runs this.
HERE = Path(__file__).resolve().parent

RUN_SCHEMA = """
{
  "date": "2026-08-12",
  "gender": "male",
  "personas": ["test_audit_jordan", "test_audit_miles"],
  "photos": [
    {
      "filename": "mens_casual_office_look_18.jpg",
      "category": "mens_casual",
      "scenarios": [
        {"id": "M1", "occasion": "...", "weather": "...", "said": "...",
         "observation": "<stage text>", "read": "<stage text>", "room": "<stage text>",
         "needs_clarification": false,
         "personas": {
           "test_audit_jordan": {"taste": "<text>", "call": "<text>"},
           "test_audit_miles":  {"taste": "<text>", "call": "<text>"}
         }}
      ]
    }
  ]
}
Stage values may be strings or dicts; dicts are flattened to text for scoring.
"""

# --- Thresholds --------------------------------------------------------------
# Tuned to be loose on the first few runs. These are the numbers to revisit once
# there are a handful of reports to calibrate against — a threshold that fires
# on everything trains people to ignore the colors.

SIM_HIGH = 0.80   # at or above: "essentially the same text"
SIM_LOW = 0.55    # at or below: "meaningfully different text"

# Per stage: does high similarity across scenarios mean healthy or broken?
# THE ROOM is the inversion that matters — it is the only stage whose whole job
# is to change with the occasion, so sameness there is the headline failure.
#
# THE READ is scored on its occasion-INVARIANT parts only (see READ_STABLE_KEYS).
# Measured against the live pipeline, READ also carries `occasion_floor`,
# `judgment` and `intent`, all of which legitimately move with the occasion —
# scoring the whole block would fire a red every time the floor flipped, which
# is the pipeline working.
SCENARIO_EXPECT = {
    "observation": "same",   # perception should not move with occasion
    "read":        "same",   # craft mechanics are occasion-blind by design
    "room":        "differ",
    "taste":       "differ",
    "call":        "differ",
}

# The parts of THE READ that should hold steady regardless of where he is going.
# (READ is now scored structurally — see read_stable(); no key allowlist needed.)

# THE CALL is derived arithmetic over THE ROOM's occasion_fit and THE READ's worst
# break severity. Neither input is persona-aware, so the verdict is IDENTICAL
# across personas by construction — scoring it for taste differentiation would
# fire a guaranteed red on every photo forever. Taste differentiation is measured
# on THE TASTE alone.
TASTE_DIFF_STAGES = ("taste",)

# Length of each gender's rotation table in select_photos.PERSONA_ROTATIONS. This
# is the only thing this script needs to know about the roster — it advances the
# index, it never picks the pair. Kept in sync by hand, same as the scenario bank.
ROTATION_LENGTHS = {"male": 3, "female": 3}

# Rendered only on women's runs. The pipeline plumbing is gender-neutral; the
# knowledge layer underneath it is not, and a reviewer reading a thin women's
# report has no way to tell those two apart from the inside.
WOMENS_CAVEAT = (
    "TestFlight is unisex but Eura's brand graph and knowledge layer are men-first. "
    "Women's audits measure whether the pipeline plumbing works. Outputs will reflect "
    "thin women's coverage - do not conflate coverage gaps with pipeline bugs."
)

STAGE_LABELS = {
    "observation": "OBSERVATION",
    "read": "THE READ",
    "room": "THE ROOM",
    "taste": "THE TASTE",
    "call": "THE CALL",
}


def flatten(value):
    """Stage outputs arrive as strings or nested dicts; scoring needs text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        return " ".join(flatten(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(flatten(v) for v in value)
    return str(value)


def normalize(text):
    """Strip formatting noise so similarity reflects content, not punctuation."""
    text = flatten(text).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def read_stable(value):
    """Reduce THE READ to its occasion-invariant STRUCTURE for scoring.

    Two things forced this. THE READ mixes durable craft mechanics with an
    occasion_floor verdict that legitimately flips with the occasion. And the
    mechanics themselves are LLM prose — measured against the live pipeline, the
    same verdict comes back rewritten word-for-word differently between runs, so
    text similarity on it reads ~0.10 even when the assessment is identical.

    What actually holds steady is categorical: which mechanics are working versus
    breaking, how many breaks there are, and the aesthetic tags. Comparing those
    answers "did the craft verdict change" instead of "did the model pick
    different words," which is the question worth asking.
    """
    if not isinstance(value, dict):
        return value
    parts = []
    mech = value.get("mechanics")
    if isinstance(mech, dict):
        for k in sorted(mech):
            status = mech[k].get("status") if isinstance(mech[k], dict) else mech[k]
            parts.append(f"{k}={status}")
    breaks = value.get("breaks")
    if isinstance(breaks, list):
        parts.append(f"breaks={len(breaks)}")
        for b in breaks:
            sev = b.get("severity") if isinstance(b, dict) else None
            parts.append(f"break_severity={sev}")
    aes = value.get("aesthetic")
    if isinstance(aes, list):
        parts.append("aesthetic=" + ",".join(sorted(str(a) for a in aes)))
    return " ".join(parts) if parts else value


def persona_cards(user_ids):
    """Who was being tested, read out of the shared roster.

    A report is read days later, often by whoever did not run it, and
    `test_audit_elena` in a column header does not tell that reader what Elena
    likes — so every taste judgement below it has to be taken on faith. This
    block is what makes the report standalone.

    Parsed from references/personas.md rather than passed through run.json,
    because that file is already the single source of truth for the roster and a
    second copy in the run artifact is a second thing to drift. Best-effort: a
    missing or unreadable roster returns nothing and the report renders without
    the block rather than failing the build.
    """
    ref = HERE.parent / "references" / "personas.md"
    try:
        md = ref.read_text(encoding="utf-8")
    except OSError:
        return {}

    genders = dict(re.findall(r"`user_id`:\s*`(\w+)`\s*·\s*gender:\s*\*\*(\w+)\*\*", md))
    names = dict(re.findall(r"##\s+([A-Z][a-z]+)\s+—.*?\n+`user_id`:\s*`(\w+)`", md))
    name_by_id = {uid: nm for nm, uid in names.items()}

    out = {}
    for block in re.findall(r"(set_profile\(.*?\n\))", md, re.S):
        try:
            call = ast.parse(block, mode="eval").body
            kw = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
        except (SyntaxError, ValueError):
            continue
        uid = kw.get("user_id")
        if uid not in user_ids:
            continue
        ti = kw.get("taste_identity") or {}
        kf = kw.get("known_facts") or {}
        ident = kf.get("identity") or {}
        colors = kw.get("colors") or {}
        analysis = colors.get("analysis") or {}
        out[uid] = {
            "name": name_by_id.get(uid, uid),
            "gender": genders.get(uid, ""),
            "taste": " / ".join(x for x in (ti.get("practical"), ti.get("aspirational"),
                                            ti.get("emotional")) if x),
            "anchor": ti.get("synthesized_anchor", ""),
            "confidence": ti.get("confidence"),
            "build": " · ".join(x for x in (ident.get("build"), ident.get("occupation"),
                                            ident.get("age_range")) if x),
            # A persona with no colour analysis says something real about her —
            # Sam has not settled on one yet — so say that rather than rendering
            # an empty list next to a bare "(unknown)".
            "palette": (
                ", ".join(analysis["best_colors"])
                + (f" ({analysis['undertone']})"
                   if analysis.get("undertone") and analysis["undertone"] != "unknown" else "")
            ) if analysis.get("best_colors") else "no colour analysis yet",
            "prefers": (kf.get("preferences") or [])[:3],
            "rejects": (kf.get("rejections") or [])[:2],
        }
    return out


def call_stable(value):
    """Reduce THE CALL to its verdict token before scoring.

    Same problem read_stable() solves for THE READ, and the same shape of fix.
    CALL is a THREE-VALUE verdict (yes / almost / no) wrapped in short prose that
    is rewritten every run. Scoring the prose with text similarity and expecting
    it to "differ" across occasions flags a red whenever two contrasting
    scenarios legitimately share a verdict — a floral maxi that is wrong for a
    six-hour flight AND wrong for the dinner after it is the pipeline being
    right. Measured on audit-9c94daa4: both red flags in the run were exactly
    this, at 0.89 and 0.95 prose overlap over identical verdicts.

    Comparing the token keeps the signal that matters — a verdict that does NOT
    move across a deliberately contrasting pair is THE ROOM failing to reach THE
    CALL — while the wording stops voting. With three possible values the score
    is effectively binary, which is the honest resolution of a coarse output
    rather than a loss of precision.
    """
    if isinstance(value, dict) and value.get("call"):
        return str(value["call"]).lower().strip()
    return value


def stage_failed(value):
    """Did this stage fail rather than produce an answer?

    run.py degrades a failed stage to {"error": ..., "_stage_failed": True} so a
    transient reasoner error cannot destroy the whole photo loop. It is NOT None
    and NOT empty — flatten() happily turns that dict into the text of the error
    message, which then scores as though the stage had said something.
    """
    if value is None:
        return True
    return bool(isinstance(value, dict) and (value.get("_stage_failed") or "error" in value))


def similarity(a, b):
    """Text similarity, or None when the comparison cannot honestly be made.

    Scoring a failed stage manufactures a finding out of an infrastructure
    failure, in both directions and silently:

      * one side failed  -> a low ratio -> "unstable across contexts", a red
        flag against a stage that may be perfectly stable
      * BOTH sides failed -> the two error strings are near-identical -> a HIGH
        ratio -> "stable", a green pass on two dead cells

    The second is the dangerous one: a photo whose stage failed in every context
    reads as the cleanest result in the report. Neither is a measurement.
    """
    if stage_failed(a) or stage_failed(b):
        return None
    na, nb = normalize(a), normalize(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def grade(sim, expect):
    """Map a similarity score to a flag, given what the stage should do.

    Returns (level, note). Levels: 'ok', 'warn', 'bad', 'na'.
    """
    if sim is None:
        return "na", "not comparable"
    if expect == "same":
        if sim >= SIM_HIGH:
            return "ok", f"stable ({sim:.2f})"
        if sim >= SIM_LOW:
            return "warn", f"drifting ({sim:.2f})"
        return "bad", f"unstable across contexts ({sim:.2f})"
    else:
        if sim <= SIM_LOW:
            return "ok", f"differentiated ({sim:.2f})"
        if sim < SIM_HIGH:
            return "warn", f"weak differentiation ({sim:.2f})"
        return "bad", f"near-identical output ({sim:.2f})"


def consistency_check(observation, read):
    """Catch a READ that critiques garments OBSERVATION never reported.

    Per-stage flags compare cells against each other and would miss a pipeline
    that is internally incoherent but consistently so. This is a coarse
    heuristic — a garment vocabulary overlap — not a semantic check.
    """
    garments = {
        "blazer", "jacket", "coat", "shirt", "tee", "t-shirt", "polo", "sweater",
        "knit", "hoodie", "sweatshirt", "vest", "waistcoat", "trousers", "pants",
        "jeans", "chinos", "shorts", "skirt", "dress", "boots", "sneakers",
        "loafers", "oxfords", "derbies", "sandals", "hat", "cap", "scarf",
        "belt", "tie", "flannel", "henley", "cardigan", "parka", "suit",
    }
    obs_words = set(normalize(observation).split()) & garments
    read_words = set(normalize(read).split()) & garments
    if not read_words:
        return "na", "no garment terms in READ"
    unseen = read_words - obs_words
    if not obs_words:
        return "na", "no garment terms in OBSERVATION"
    if unseen:
        return "warn", "READ names garments OBSERVATION did not: " + ", ".join(sorted(unseen))
    return "ok", "garment vocabulary consistent"


def score_photo(photo, personas):
    """Compute every flag for one photo. Returns the photo dict with 'flags' added."""
    scenarios = photo.get("scenarios", [])
    flags = {"scenario": {}, "taste": {}, "consistency": [], "red_count": 0, "warn_count": 0}

    def bump(level):
        if level == "bad":
            flags["red_count"] += 1
        elif level == "warn":
            flags["warn_count"] += 1

    # Scenario differentiation needs exactly two scenarios to compare. The probe
    # scenario (no occasion) is excluded — comparing a stated occasion against an
    # omitted one measures the omission, not the pipeline.
    comparable = [s for s in scenarios if s.get("id") != "P1"]

    if len(comparable) == 2:
        a, b = comparable
        for stage in ("observation", "read", "room"):
            va, vb = a.get(stage), b.get(stage)
            if stage == "read":
                va, vb = read_stable(va), read_stable(vb)
            sim = similarity(va, vb)
            level, note = grade(sim, SCENARIO_EXPECT[stage])
            if sim is None:
                # Name the failing side AND why. "not comparable" alone sent a
                # reader hunting through raw logs to find out which cell died.
                missing = [s.get("id", "?") for s, v in ((a, va), (b, vb)) if stage_failed(v)]
                reason = next(
                    (v.get("error") for v in (a.get(stage), b.get(stage))
                     if isinstance(v, dict) and v.get("error")), None
                )
                note = f"{note} — stage failed in {', '.join(missing)}"
                if reason:
                    note = f"{note}: {str(reason)[:160]}"
                flags.setdefault("failed_cells", []).append(
                    {"stage": stage, "scenarios": missing, "error": reason}
                )
            flags["scenario"][stage] = {
                "sim": None if sim is None else round(sim, 3),
                "level": level,
                "note": note,
            }
            bump(level)

        for stage in ("taste", "call"):
            sims = []
            skipped = 0
            for p in personas:
                pa = (a.get("personas") or {}).get(p, {})
                pb = (b.get("personas") or {}).get(p, {})
                if pa.get(stage) or pb.get(stage):
                    va, vb = pa.get(stage), pb.get(stage)
                    if stage == "call":
                        # Score the verdict, not the prose around it. See call_stable().
                        va, vb = call_stable(va), call_stable(vb)
                    s = similarity(va, vb)
                    # A failed persona cell must not be averaged in as a number.
                    # Dropping it keeps the mean over the cells that actually ran.
                    if s is None:
                        skipped += 1
                    else:
                        sims.append(s)
            if sims:
                sim = sum(sims) / len(sims)
                level, note = grade(sim, SCENARIO_EXPECT[stage])
                if skipped:
                    note = f"{note} — {skipped} persona cell(s) failed and were excluded"
                flags["scenario"][stage] = {"sim": round(sim, 3), "level": level, "note": note}
                bump(level)
            elif skipped:
                flags["scenario"][stage] = {
                    "sim": None, "level": "na",
                    "note": f"not comparable — all {skipped} persona cell(s) failed",
                }
                flags.setdefault("failed_cells", []).append({"stage": stage, "scenarios": ["all"]})

    # Taste differentiation: same photo, same scenario, two personas. This is the
    # flag closest to Eura's actual differentiator, so it is reported per scenario
    # rather than averaged away.
    #
    # The probe is excluded here too. When THE ROOM correctly defers, both personas
    # get the same "waiting on the occasion" answer — identical output is the right
    # answer, so scoring it as a taste collapse would flag the pipeline for working.
    if len(personas) >= 2:
        p1, p2 = personas[0], personas[1]
        for s in comparable:
            sid = s.get("id", "?")
            per = s.get("personas") or {}
            entry = {}
            for stage in TASTE_DIFF_STAGES:
                v1 = (per.get(p1) or {}).get(stage)
                v2 = (per.get(p2) or {}).get(stage)
                if v1 is None and v2 is None:
                    continue
                sim = similarity(v1, v2)
                level, note = grade(sim, "differ")
                if sim is None:
                    missing = [p for p, v in ((p1, v1), (p2, v2)) if stage_failed(v)]
                    note = f"{note} — stage failed for {', '.join(missing)}"
                    flags.setdefault("failed_cells", []).append(
                        {"stage": stage, "scenario": sid, "personas": missing}
                    )
                entry[stage] = {
                    "sim": None if sim is None else round(sim, 3),
                    "level": level,
                    "note": note,
                }
                bump(level)
            if entry:
                flags["taste"][sid] = entry

    for s in scenarios:
        level, note = consistency_check(s.get("observation"), s.get("read"))
        flags["consistency"].append({"scenario": s.get("id", "?"), "level": level, "note": note})
        bump(level)

    photo["flags"] = flags
    return photo


# --- HTML --------------------------------------------------------------------

CSS = """
:root{--bg:#0f1115;--card:#171a21;--line:#262b35;--txt:#e6e8ec;--dim:#9aa3b2;
--ok:#3fb950;--warn:#d29922;--bad:#f85149;--na:#484f5b;--accent:#7c9cf5}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:32px 24px 80px}
h1{font-size:26px;margin:0 0 4px;letter-spacing:-.01em}
h2{font-size:19px;margin:0 0 2px;letter-spacing:-.01em}
.sub{color:var(--dim);font-size:13px;margin-bottom:28px}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 28px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px 16px;min-width:112px}
.who{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));
gap:12px;margin:0 0 28px}
.who .p{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:14px 16px}
.who .nm{font-size:15px;font-weight:600;letter-spacing:-.01em}
.who .uid{font-size:11px;color:var(--dim);margin-left:7px;font-weight:400}
.who .taste{color:var(--accent);font-size:12.5px;margin-top:3px}
.who .anchor{color:var(--dim);font-size:12px;margin-top:8px;font-style:italic;
line-height:1.5}
.who dl{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;margin:10px 0 0;
font-size:12px}
.who dt{color:var(--dim);text-transform:uppercase;letter-spacing:.05em;
font-size:10.5px;padding-top:2px}
.who dd{margin:0;color:#c9d1d9}
.who .thin{color:var(--warn)}
.stat .n{font-size:22px;font-weight:600}
.stat .l{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:20px;margin-bottom:18px}
.card.has-red{border-color:#5c2b2b}
.cat{display:inline-block;font-size:11px;color:var(--dim);background:#1f242e;
border-radius:5px;padding:2px 8px;margin-left:8px;vertical-align:middle}
.photo-link{color:var(--txt);text-decoration:none;border-bottom:1px dashed transparent;
transition:border-color .12s ease}
.photo-link:hover{border-bottom-color:var(--accent);color:var(--accent)}
.photo-link::after{content:" ↗";color:var(--dim);font-size:14px;font-weight:400}
.ctx{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:14px 0 6px}
.ctxbox{background:#12151b;border:1px solid var(--line);border-radius:8px;padding:11px 13px}
.ctxbox .id{font-size:11px;color:var(--accent);font-weight:600;letter-spacing:.05em}
.ctxbox .occ{font-size:13px;margin-top:3px}
.ctxbox .met{font-size:11px;color:var(--dim);margin-top:5px}
table{width:100%;border-collapse:collapse;margin-top:14px;font-size:13px}
th{text-align:left;color:var(--dim);font-size:11px;text-transform:uppercase;
letter-spacing:.06em;padding:7px 10px;border-bottom:1px solid var(--line);font-weight:500}
td{padding:8px 10px;border-bottom:1px solid #1d222b;vertical-align:top}
tr:last-child td{border-bottom:none}
.stage{font-weight:600;font-size:12px;letter-spacing:.03em;white-space:nowrap}
.flag{display:inline-flex;align-items:center;gap:6px;font-size:12px}
.dot{width:8px;height:8px;border-radius:50%;flex:none}
.ok .dot{background:var(--ok)} .warn .dot{background:var(--warn)}
.bad .dot{background:var(--bad)} .na .dot{background:var(--na)}
.ok{color:var(--ok)} .warn{color:var(--warn)} .bad{color:var(--bad)} .na{color:var(--na)}
details{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}
summary{cursor:pointer;color:var(--dim);font-size:12px;user-select:none}
summary:hover{color:var(--txt)}
.out{margin-top:10px}
.out h4{font-size:11px;color:var(--accent);margin:12px 0 4px;letter-spacing:.06em;
text-transform:uppercase}
pre{background:#0c0e12;border:1px solid var(--line);border-radius:7px;padding:11px 13px;
white-space:pre-wrap;word-wrap:break-word;font-size:12px;line-height:1.5;
color:#c9d1d9;margin:0 0 8px;max-height:340px;overflow:auto}
.note{color:var(--dim);font-size:12px}
.probe{background:#1a2030;border:1px solid #2d3a55;border-radius:8px;padding:11px 14px;
margin:14px 0;font-size:13px}
.foot{margin-top:36px;padding-top:20px;border-top:1px solid var(--line);
color:var(--dim);font-size:12px}
.covrow{display:flex;justify-content:space-between;padding:4px 0;font-size:12px;
border-bottom:1px solid #1d222b}
.caveat{background:#1c1a12;border:1px solid #3d3520;border-radius:8px;padding:12px 15px;
color:#d8cfa8;font-size:12.5px;margin-bottom:24px}
.prose-tables{margin-top:18px}
.prose-block{margin-top:16px;background:#12151b;border:1px solid var(--line);
border-radius:8px;padding:14px 16px}
.prose-head{margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.prose-head .pid{color:var(--accent);font-weight:600;font-size:12px;
letter-spacing:.06em;margin-right:8px}
.prose-head .pocc{font-size:14px}
table.prose{font-size:13px;margin:0}
table.prose th{color:var(--dim);font-size:11px;text-transform:uppercase;
letter-spacing:.05em;font-weight:500;padding:6px 10px;border-bottom:1px solid var(--line);
text-align:left}
table.prose td{padding:9px 10px;border-bottom:1px solid #1d222b;line-height:1.5;
vertical-align:top;color:#d1d6de}
table.prose .row-label{color:var(--dim);font-size:11px;text-transform:uppercase;
letter-spacing:.06em;font-weight:600;white-space:nowrap;width:135px}
table.prose td.shared{color:#c9d1d9;font-style:normal}
table.prose .shared-tag{display:inline-block;margin-left:10px;padding:1px 7px;
background:#1f242e;border-radius:8px;color:var(--dim);font-size:10px;
text-transform:uppercase;letter-spacing:.05em;vertical-align:middle}
table.prose tr.voided td{opacity:.45;text-decoration:line-through}
.pill{display:inline-block;padding:2px 9px;border-radius:10px;font-size:11px;
font-weight:600;letter-spacing:.06em}
.pill-ok{background:rgba(63,185,80,.15);color:var(--ok)}
.pill-warn{background:rgba(210,153,34,.15);color:var(--warn)}
.pill-bad{background:rgba(248,81,73,.15);color:var(--bad)}
.pill-na{background:rgba(72,79,91,.15);color:var(--na)}
.pending{color:var(--dim);font-style:italic;font-size:12px}
.cache-hint{color:var(--dim);font-size:10.5px;text-transform:uppercase;
letter-spacing:.05em;margin-left:4px}
.voided-note{margin-top:10px;padding:9px 11px;background:#1c1a12;
border:1px solid #3d3520;border-radius:6px;color:#d8cfa8;font-size:11.5px}
"""


def esc(x):
    return html.escape(flatten(x))


def pretty(x):
    """Render a stage output for human reading.

    Stage outputs arrive as structured dicts. Flattening them for display throws
    away every field label, turning THE ROOM into "on False nobody wears a suit"
    — technically the content, practically unreadable. Scoring uses flatten();
    display uses this.
    """
    if isinstance(x, (dict, list)):
        return html.escape(json.dumps(x, indent=2, ensure_ascii=False))
    return html.escape(str(x))


def flag_html(f):
    if not f:
        return '<span class="flag na"><span class="dot"></span>—</span>'
    return (f'<span class="flag {f["level"]}"><span class="dot"></span>'
            f'{esc(f["note"])}</span>')


# --- Prose extractors --------------------------------------------------------
# Each extractor pulls one row's worth of prose from a stage's structured output.
# Deterministic string operations only — no LLM, no editorial judgment. If a
# field is absent, return an em-dash rather than fabricating.

_CALL_STYLE = {"yes": "ok", "almost": "warn", "no": "bad"}


def cell_call(call_dict):
    """CALL row: yes / almost / no with a colored pill."""
    if not isinstance(call_dict, dict):
        return "—"
    verdict = str(call_dict.get("call") or "").lower().strip()
    if not verdict:
        return "—"
    level = _CALL_STYLE.get(verdict, "na")
    return (f'<span class="pill pill-{level}">{html.escape(verdict.upper())}</span>')


def cell_observation(obs_dict):
    """OBSERVATION row: literal garment list.

    Marcus + Wahab asked for literal ("light blue button-up shirt, khaki pleated
    trousers…") over editorial ("all garments caught"). Editorial would require
    a judgment cell in a report whose whole point is that the deterministic
    parts can be trusted — a soft claim next to hard ones is worse than no claim.
    """
    if not isinstance(obs_dict, dict):
        return "—"
    garments = obs_dict.get("garments") or []
    if not garments:
        return "—"
    parts = []
    for g in garments:
        if not isinstance(g, dict):
            continue
        colors = ", ".join(g.get("colors") or []) or ""
        desc = g.get("description") or ""
        piece = (colors + " " + desc).strip()
        if piece:
            parts.append(piece)
    return html.escape("; ".join(parts)) if parts else "—"


def cell_read(read_dict):
    """READ row: '<N> break(s): <ids>' or 'no breaks'. Verdict, not prose."""
    if not isinstance(read_dict, dict):
        return "—"
    breaks = read_dict.get("breaks") or []
    if not breaks:
        return "no breaks"
    ids = []
    for b in breaks:
        if isinstance(b, dict):
            bid = b.get("id") or b.get("mechanic") or "unnamed"
            sev = b.get("severity") or ""
            ids.append(f"{bid} ({sev})" if sev else bid)
    n = len(breaks)
    label = "break" if n == 1 else "breaks"
    return f"{n} {label}: " + html.escape(", ".join(ids))


def cell_room(room_dict):
    """ROOM row: fit verdict + short clash reason.

    For a probe (no occasion), needs_clarification is the interesting bit, not
    the fit — surface that instead.
    """
    if not isinstance(room_dict, dict):
        return "—"
    if room_dict.get("needs_clarification"):
        q = room_dict.get("clarifying_question") or ""
        return "asked for clarification" + (f" — {html.escape(q)}" if q else "")
    fit = str(room_dict.get("occasion_fit") or "").lower().strip()
    if not fit:
        return "—"
    fit_disp = f'<strong>{html.escape(fit.upper())}</strong>'
    clashes = room_dict.get("what_clashes") or ""
    if clashes:
        return f'{fit_disp} — {html.escape(clashes)}'
    return fit_disp


def cell_taste_alignment(taste_dict):
    """TASTE alignment row: on_lane / adjacent / off_lane."""
    if not isinstance(taste_dict, dict):
        return "—"
    align = taste_dict.get("direction_alignment")
    if isinstance(align, dict):
        val = align.get("aligned")
    else:
        val = align
    if not val:
        return "—"
    return f'<strong>{html.escape(str(val))}</strong>'


def cell_taste_fix(taste_dict):
    """TASTE fix row: the rank-1 fix sentence, or 'no fix' when the register
    is agree/enhance and no gap was surfaced."""
    if not isinstance(taste_dict, dict):
        return "—"
    fixes = taste_dict.get("fixes") or []
    if not fixes:
        enh = taste_dict.get("enhancement")
        if enh:
            return f'<em>enhancement:</em> {html.escape(str(enh))}'
        return "<em>no fix — register agrees</em>"
    top = fixes[0] if isinstance(fixes[0], dict) else {}
    fix = top.get("fix") or ""
    return html.escape(str(fix)) if fix else "—"


def cell_taste_recognition(taste_dict):
    """TASTE recognition row: how the outfit reads relative to the persona lane."""
    if not isinstance(taste_dict, dict):
        return "—"
    rec = taste_dict.get("recognition")
    if not rec:
        return "<em>—</em>"
    return html.escape(str(rec))


def cell_coaching(coaching_dict):
    """COACHING row: the spoken line, or a placeholder when inspect_coaching is
    not yet available. Voiding on narration_failed=true is handled at the ROW
    level, not per cell — a row with a failure line in one column and a real
    line in the other cannot be read as a persona comparison.
    """
    if coaching_dict is None:
        return '<span class="pending">not available — inspect_coaching pending</span>'
    if not isinstance(coaching_dict, dict):
        return "—"
    spoken = coaching_dict.get("spoken") or ""
    if not spoken:
        return "—"
    hint = ""
    if coaching_dict.get("cache") == "hit":
        hint = ' <span class="cache-hint">(cached)</span>'
    return html.escape(str(spoken)) + hint


def coaching_row_voided(scenario, personas):
    """Void the COACHING row when any persona in it reports narration_failed.

    After PR #1 the flag is gone and used_fork is out of the return shape.
    narration_failed is the remaining signal that a spoken line was rendered
    from the narrator's fallback rather than from a real generation — set BEFORE
    the model call so it stays true when the call fails. A failure line is now
    the correct output for a no-verdict turn (see #713), so a row containing a
    failure line is NOT itself voided; only a narrator FAILURE (network, bad
    response, fallback returned) voids the row, because that is the one case a
    line was returned that the pipeline did not actually produce.

    A row that mixes one real line and one narrator-failure line looks like it
    is measuring persona differentiation when in fact half the row is the
    fallback. Voiding by row rather than by cell keeps the invariant from #705
    intact under the new field.
    """
    per = scenario.get("personas") or {}
    for p in personas:
        c = (per.get(p) or {}).get("coaching")
        if isinstance(c, dict) and c.get("narration_failed") is True:
            return True
    return False


PROSE_ROWS = [
    ("CALL",              "call",         cell_call,                "call"),
    ("OBSERVATION",       "observation",  cell_observation,         "shared"),
    ("READ verdict",      "read",         cell_read,                "shared"),
    ("ROOM",              "room",         cell_room,                "shared"),
    ("TASTE alignment",   "taste",        cell_taste_alignment,     "taste"),
    ("TASTE fix",         "taste",        cell_taste_fix,           "taste"),
    ("TASTE recognition", "taste",        cell_taste_recognition,   "taste"),
    ("COACHING",          "coaching",     cell_coaching,            "coaching"),
]
# (label, stage_key, extractor, scope). scope determines where the extractor
# reads from: "shared" -> scenario dict (persona-blind); "taste"/"call"/
# "coaching" -> per-persona subdict.


def render_prose_tables(photo, personas):
    """One sub-table per scenario, two columns per persona. Rows are prose
    extracted deterministically from the JSON. This is the review surface
    Marcus + Wahab actually look at."""
    scenarios = photo.get("scenarios", [])
    parts = ['<div class="prose-tables">']
    for s in scenarios:
        sid = s.get("id", "?")
        occ = s.get("occasion") or "— unstated (probe) —"
        parts.append(f'<div class="prose-block">')
        parts.append(f'<div class="prose-head"><span class="pid">{esc(sid)}</span>'
                     f' <span class="pocc">{esc(occ)}</span></div>')

        voided = coaching_row_voided(s, personas)

        parts.append('<table class="prose"><thead><tr><th></th>')
        for p in personas:
            parts.append(f'<th>{esc(p)}</th>')
        parts.append('</tr></thead><tbody>')

        per = s.get("personas") or {}
        for label, stage_key, fn, scope in PROSE_ROWS:
            row_cls = ""
            if stage_key == "coaching" and voided:
                row_cls = "voided"
            parts.append(f'<tr class="{row_cls}"><td class="row-label">{esc(label)}</td>')
            if scope == "shared":
                cell = fn(s.get(stage_key))
                # Shared rows are persona-blind by design — OBSERVATION, THE READ,
                # and THE ROOM do not know which persona is looking. Label that
                # explicitly so the wide cell reads as intentional rather than
                # as a broken table.
                parts.append(f'<td colspan="{len(personas)}" class="shared">'
                             f'{cell}<span class="shared-tag">'
                             f'shared across {len(personas)} personas</span></td>')
            else:
                for p in personas:
                    pd = per.get(p) or {}
                    cell = fn(pd.get(stage_key))
                    parts.append(f'<td>{cell}</td>')
            parts.append('</tr>')
        parts.append('</tbody></table>')

        if voided:
            parts.append('<div class="voided-note">Row voided: at least one persona '
                         'reported narration_failed, so the coaching line came from the '
                         'narrator\'s fallback rather than from the artifact above. Do '
                         'not read the row as evidence of persona differentiation.</div>')
        parts.append('</div>')
    parts.append('</div>')
    return "".join(parts)


def render(run, state):
    photos = run.get("photos", [])
    personas = run.get("personas", [])
    total_red = sum(p.get("flags", {}).get("red_count", 0) for p in photos)
    total_warn = sum(p.get("flags", {}).get("warn_count", 0) for p in photos)
    cells = len(photos) * 2 * max(len(personas), 1)

    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>Eura Pipeline Audit — {esc(run.get('date',''))}</title>",
        f"<style>{CSS}</style></head><body><div class='wrap'>",
        f"<h1>Eura Pipeline Audit</h1>",
        f"<div class='sub'>{esc(run.get('date',''))} · personas "
        f"{esc(', '.join(personas))} · {len(photos)} photos · {cells} cells</div>",
        "<div class='caveat'>Flags are text-similarity arithmetic over LLM prose. "
        "A stage can rephrase heavily while meaning the same thing (false green on "
        "THE ROOM) or say different things in similar words (false red). Treat the "
        "colors as triage that decides what to read, not as a verdict.</div>",
    ]

    if run.get("gender") == "female":
        parts.append(f"<div class='caveat'>{esc(WOMENS_CAVEAT)}</div>")

    # Who was being tested. Without this, every taste judgement below has to be
    # taken on faith — a reader cannot tell an off_lane call from a wrong one
    # without knowing what the lane is.
    cards = persona_cards(set(personas))
    if cards:
        parts.append("<div class='who'>")
        for uid in personas:  # run order, so it matches the column order below
            c = cards.get(uid)
            if not c:
                continue
            conf = c.get("confidence")
            # Sam's low confidence is the whole point of her — she tests whether
            # TASTE degrades gracefully, so a thin read on her is the expected
            # result rather than a finding. Say so where it will be read.
            thin = (f"<span class='thin'> · confidence {conf} — deliberately thin, "
                    f"expect degraded taste output</span>") if isinstance(conf, (int, float)) and conf < 0.5 else \
                   (f" · confidence {conf}" if conf is not None else "")
            parts.append(
                f"<div class='p'><div class='nm'>{esc(c['name'])}"
                f"<span class='uid'>{esc(uid)} · {esc(c['gender'])}{thin}</span></div>"
                f"<div class='taste'>{esc(c['taste'])}</div>"
            )
            rows = []
            if c["build"]:
                rows.append(("Who", esc(c["build"])))
            if c["palette"]:
                rows.append(("Palette", esc(c["palette"])))
            if c["prefers"]:
                rows.append(("Prefers", esc("; ".join(c["prefers"]))))
            if c["rejects"]:
                rows.append(("Avoids", esc("; ".join(c["rejects"]))))
            if rows:
                parts.append("<dl>" + "".join(
                    f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>")
            if c["anchor"]:
                parts.append(f"<div class='anchor'>“{esc(c['anchor'])}”</div>")
            parts.append("</div>")
        parts.append("</div>")

    parts += [
        "<div class='bar'>",
        f"<div class='stat'><div class='n' style='color:var(--bad)'>{total_red}</div>"
        "<div class='l'>Red flags</div></div>",
        f"<div class='stat'><div class='n' style='color:var(--warn)'>{total_warn}</div>"
        "<div class='l'>Warnings</div></div>",
        f"<div class='stat'><div class='n'>{len(photos)}</div>"
        "<div class='l'>Photos</div></div>",
        f"<div class='stat'><div class='n'>{cells}</div>"
        "<div class='l'>Cells</div></div>",
        "</div>",
    ]

    for photo in photos:
        f = photo.get("flags", {})
        scenarios = photo.get("scenarios", [])
        cls = "card has-red" if f.get("red_count") else "card"
        parts.append(f"<div class='{cls}'>")
        # Filename is the click target for the photo. When a Drive link is
        # attached at build time (added by the run generator, not by the pipeline
        # itself), the filename opens the source image in a new tab so a reviewer
        # can look at what OBSERVATION was reading from without hunting Drive.
        # When no link is present, the filename renders as plain text — the
        # report still works, it just costs a Drive lookup.
        fname = photo.get('filename', '')
        link = photo.get('drive_link')
        if link:
            title_html = (f"<h2><a href='{esc(link)}' target='_blank' "
                          f"rel='noopener' class='photo-link'>{esc(fname)}</a>"
                          f"<span class='cat'>{esc(photo.get('category',''))}</span></h2>")
        else:
            title_html = (f"<h2>{esc(fname)}"
                          f"<span class='cat'>{esc(photo.get('category',''))}</span></h2>")
        parts.append(title_html)

        # Context pair
        parts.append("<div class='ctx'>")
        for s in scenarios:
            occ = s.get("occasion") or "— occasion not stated (probe) —"
            parts.append(
                f"<div class='ctxbox'><div class='id'>{esc(s.get('id','?'))}</div>"
                f"<div class='occ'>{esc(occ)}</div>"
                f"<div class='met'>{esc(s.get('weather',''))}"
                f"{' · said: ' + esc(s.get('said','')) if s.get('said') else ''}</div></div>")
        parts.append("</div>")

        # Probe callout — the defer-and-ask behavior is worth more than a cell.
        probe = next((s for s in scenarios if s.get("id") == "P1"), None)
        if probe is not None:
            fired = probe.get("needs_clarification")
            if fired:
                parts.append("<div class='probe'><strong class='ok'>Probe passed.</strong> "
                             "Occasion was unstated and THE ROOM asked rather than guessing.</div>")
            else:
                parts.append("<div class='probe'><strong class='bad'>Probe failed.</strong> "
                             "Occasion was unstated but THE ROOM returned a confident fit "
                             "verdict instead of firing needs_clarification.</div>")

        # Scenario differentiation table
        parts.append("<table><tr><th>Stage</th><th>Across scenarios</th>"
                     "<th>Across personas</th></tr>")
        taste_flags = f.get("taste", {})
        for stage in ("observation", "read", "room", "taste", "call"):
            sc = f.get("scenario", {}).get(stage)
            # Persona column only applies to the two persona-aware stages.
            if stage in TASTE_DIFF_STAGES:
                worst, worst_f = None, None
                for sid, entry in taste_flags.items():
                    e = entry.get(stage)
                    if not e:
                        continue
                    rank = {"bad": 3, "warn": 2, "ok": 1, "na": 0}
                    if worst is None or rank[e["level"]] > rank[worst]:
                        worst, worst_f = e["level"], e
                pc = flag_html(worst_f)
            else:
                pc = ("<span class='note'>n/a — derived from ROOM+READ, "
                      "persona-invariant</span>") if stage == "call" else \
                     "<span class='note'>n/a — stage is persona-blind</span>"
            parts.append(f"<tr><td class='stage'>{STAGE_LABELS[stage]}</td>"
                         f"<td>{flag_html(sc)}</td><td>{pc}</td></tr>")
        parts.append("</table>")

        for c in f.get("consistency", []):
            if c["level"] in ("warn", "bad"):
                lvl = c["level"]
                parts.append(f"<div style='margin-top:10px' class='flag {lvl}'>"
                             f"<span class='dot'></span>{esc(c['scenario'])}: "
                             f"{esc(c['note'])}</div>")

        # Prose tables — the review surface. See render_prose_tables() and
        # the PROSE_ROWS spec above.
        parts.append(render_prose_tables(photo, personas))

        # Collapsed raw output — the fallback for when you need to see the exact
        # break objects or field values the prose row could not fit.
        parts.append("<details><summary>Show raw pipeline output</summary><div class='out'>")
        for s in scenarios:
            parts.append(f"<h4>{esc(s.get('id','?'))} — {esc(s.get('occasion') or 'unstated')}</h4>")
            for stage in ("observation", "read", "room"):
                if s.get(stage):
                    parts.append(f"<h4>{STAGE_LABELS[stage]}</h4>"
                                 f"<pre>{pretty(s.get(stage))}</pre>")
            for p in personas:
                pd = (s.get("personas") or {}).get(p, {})
                for stage in ("taste", "call"):
                    if pd.get(stage):
                        parts.append(f"<h4>{STAGE_LABELS[stage]} · {esc(p)}</h4>"
                                     f"<pre>{pretty(pd.get(stage))}</pre>")
        parts.append("</div></details></div>")

    # Cumulative coverage
    if state:
        ps = state.get("photos", {})
        cov = {}
        for fn, meta in ps.items():
            c = meta.get("category", "uncategorized")
            cov.setdefault(c, {"n": 0, "uses": 0})
            cov[c]["n"] += 1
            cov[c]["uses"] += meta.get("usage_count", 0)
        parts.append("<div class='foot'><strong>Cumulative coverage</strong>"
                     f" · run {state.get('run_count', 0)} · "
                     f"{len(ps)} photos touched<br><br>")
        for c in sorted(cov):
            parts.append(f"<div class='covrow'><span>{esc(c)}</span>"
                         f"<span>{cov[c]['n']} photos · {cov[c]['uses']} runs</span></div>")
        parts.append("</div>")

    parts.append("</div></body></html>")
    return "".join(parts)


def migrate_state(state):
    """Split the pre-gender `persona_rotation_index` into one index per gender.

    Duplicated verbatim in select_photos.py — see the note there. Transparent by
    design: an old manifest keeps working with no operator action and comes out in
    the new shape after one run.
    """
    state = state or {}
    if "male_rotation_index" not in state and "persona_rotation_index" in state:
        state["male_rotation_index"] = state.get("persona_rotation_index", 0)
        state["female_rotation_index"] = 0
    state.pop("persona_rotation_index", None)
    state.setdefault("male_rotation_index", 0)
    state.setdefault("female_rotation_index", 0)
    return state


def update_state(state, run):
    """Fold this run into the manifest. Skipping this makes coverage fiction."""
    state = migrate_state(state or {})
    state.setdefault("version", 1)
    state.setdefault("created", date.today().isoformat())
    state.setdefault("photos", {})
    state.setdefault("runs", [])

    run_date = run.get("date", date.today().isoformat())
    personas = run.get("personas", [])
    red = 0

    for photo in run.get("photos", []):
        fn = photo.get("filename")
        if not fn:
            continue
        entry = state["photos"].setdefault(
            fn, {"category": photo.get("category", "uncategorized"),
                 "usage_count": 0, "last_used": None, "history": []})
        entry["usage_count"] += 1
        entry["last_used"] = run_date
        rc = photo.get("flags", {}).get("red_count", 0)
        red += rc
        entry["history"].append({
            "date": run_date,
            "scenarios": [s.get("id") for s in photo.get("scenarios", [])],
            "personas": personas,
            "red_flags": rc,
        })

    # One run is one gender, so only that gender's index moves. Advancing both
    # would silently skip a pairing on the side that did not run.
    gender = run.get("gender", "male")
    idx_key = f"{gender}_rotation_index"
    rotation_len = ROTATION_LENGTHS.get(gender, 3)

    state["last_run"] = run_date
    state["run_count"] = state.get("run_count", 0) + 1
    state[idx_key] = (state.get(idx_key, 0) + 1) % rotation_len
    state["runs"].append({
        "date": run_date,
        "report_filename": run.get("report_filename", f"audit_{run_date}.html"),
        "gender": gender,
        "photo_count": len(run.get("photos", [])),
        "personas": personas,
        "total_cells": len(run.get("photos", [])) * 2 * max(len(personas), 1),
        "red_flag_count": red,
        "operator": run.get("operator", "unknown"),
    })
    return state


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="run JSON (see --schema)")
    ap.add_argument("--state", help="audit_state.json")
    ap.add_argument("--out", help="HTML output path")
    ap.add_argument("--state-out", help="updated manifest output path")
    ap.add_argument("--checkpoint", action="store_true",
                    help="score and print progress only; no HTML, no state write")
    ap.add_argument("--schema", action="store_true", help="print the run JSON schema and exit")
    args = ap.parse_args()

    if args.schema:
        print(RUN_SCHEMA)
        return 0

    # Every open() in this script names its encoding. run.json and the manifest carry the
    # pipeline's own LLM prose — curly quotes, em dashes, the occasional degree sign — and
    # the platform default is cp1252 on Windows, which mangles or raises on all of it.
    with open(args.run, encoding="utf-8") as f:
        run = json.load(f)

    personas = run.get("personas", [])
    for photo in run.get("photos", []):
        score_photo(photo, personas)

    red = sum(p.get("flags", {}).get("red_count", 0) for p in run.get("photos", []))
    warn = sum(p.get("flags", {}).get("warn_count", 0) for p in run.get("photos", []))

    if args.checkpoint:
        done = len(run.get("photos", []))
        print(f"Checkpoint: {done} photos scored · {red} red · {warn} warn")
        for p in run.get("photos", []):
            fl = p.get("flags", {})
            mark = "RED " if fl.get("red_count") else "    "
            print(f"  {mark}{p.get('filename')} — {fl.get('red_count',0)} red, "
                  f"{fl.get('warn_count',0)} warn")
        # THE ONE THAT WOULD HURT MOST: this fires after every photo, and it is what makes a
        # long run resumable. Failing here loses the run it was protecting.
        with open(args.run, "w", encoding="utf-8") as f:
            json.dump(run, f, indent=2)
        return 0

    state = {}
    if args.state:
        try:
            with open(args.state, encoding="utf-8") as f:
                state = json.load(f) or {}
        except FileNotFoundError:
            state = {}

    if args.out:
        run["report_filename"] = args.out.split("/")[-1]

    new_state = update_state(json.loads(json.dumps(state)), run)

    # encoding is explicit because the report renders non-ASCII of its own (the ↗
    # arrow, the · separator). Without it Python picks the platform default, which
    # is cp1252 on Windows and dies mid-write after the whole run has been paid for.
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(render(run, new_state))
        print(f"Report: {args.out}")

    if args.state_out:
        with open(args.state_out, "w", encoding="utf-8") as f:
            json.dump(new_state, f, indent=2)
        print(f"Manifest: {args.state_out}")

    print(f"\n{red} red · {warn} warn across {len(run.get('photos', []))} photos")
    worst = sorted(run.get("photos", []),
                   key=lambda p: -p.get("flags", {}).get("red_count", 0))[:3]
    for p in worst:
        if p.get("flags", {}).get("red_count"):
            print(f"  {p['filename']}: {p['flags']['red_count']} red")
    return 0


if __name__ == "__main__":
    sys.exit(main())
