"""Findings — split by HOW THEY WERE FOUND, never merged.

Board #81 is the whole reason this module is separate from the renderer. Static
analysis reads code that exists. It can find "this pipe goes nowhere"; it cannot
find "this building needs a second staircase." If the artifact rendered both
identically, a reader would assume every finding was derived from live code —
and this model exists to end exactly that failure.

Three classes, and the renderer must keep them visually distinct:

  DERIVED-STATIC  machine-found in the code. Regenerates. Trustworthy.
  DERIVED-DRIVEN  observed in a real captured run. True of THAT run — an absence
                  here is never evidence of a dead edge.
  ASSERTED        human judgement, dated, owned. See topology.ASSERTED.
"""

from __future__ import annotations

from services.sysmodel.topology import ASSERTED


def _fmt(subsystems: list[str]) -> str:
    return " + ".join(subsystems) if subsystems else "nothing"


# Board #88/#89. The taint pass does not track reads that arrive through a
# function ARGUMENT, so it under-reports reads by design — a missed read shows up
# as write-only and gets checked, whereas an invented one would hide a dead
# column forever. The direction is deliberate, but it means a write-only verdict
# is a high-recall CANDIDATE, not a proof. The caveat rides on every such finding
# rather than sitting in a methodology note nobody reads at the moment they are
# about to delete a column on this artifact's authority.
_CANDIDATE_CAVEAT = "CANDIDATE — verify before removal; reads arriving through a function argument are not tracked."


def derive_static(static: dict) -> list[dict]:
    """Every finding here is a fact about code that exists on this commit."""
    out: list[dict] = []
    columns = static["columns"]

    # 1. Write-only columns — the highest-value cell, and the one no driven run
    #    can ever produce.
    write_only = [
        (key, info) for key, info in columns.items() if info["verdict"] == "write_only" and info["written_by"]
    ]
    for key, info in sorted(write_only):
        star = info["star_only_in"]
        detail = f"Written by {_fmt(info['written_by'])}; no production reader anywhere."
        if star:
            detail += (
                f" It IS pulled into scope by a SELECT * in {_fmt(star)} and then never keyed — reachable is not read."
            )
        detail += " " + _CANDIDATE_CAVEAT

        # POINT AT THE BLIND SPOT THAT PRODUCES THE FALSE POSITIVES.
        # `items_worn` was reported write-only while genuinely rendering in the
        # coaching prompt, because the read arrives through a function ARGUMENT
        # (`s.get("items_worn")` where `s` came from a dict parameter) and
        # argument taint is not tracked. Saying "candidate, not proof" was not
        # enough on its own — it told the reader to be careful without telling
        # them where to look. Naming the exact site turns a caveat into a lead.
        suspects = (static.get("keyed_reads_untainted") or {}).get(info["column"]) or []
        evidence = [f"{w['file']}:{w['line']}" for w in info["writers"]][:4]
        if suspects:
            detail += (
                f" ⚠️ The name is read as a dict key at {', '.join(suspects[:3])}"
                f"{' and elsewhere' if len(suspects) > 3 else ''}. If any of those values "
                "originate from this column via a function argument, the column IS read and "
                "this finding is false — check there FIRST."
            )
            evidence += [f"possible arg-read: {s}" for s in suspects[:3]]

        out.append(
            {
                "class": "derived-static",
                "severity": "write-only",
                "title": f"{key} is written and never read",
                "detail": detail,
                "evidence": evidence,
                "subject": key,
                "candidate_only": True,
                "possible_arg_reads": suspects[:6],
            }
        )

    # 2. REMOVED — "one-way": written by one subsystem, read only by another.
    #
    # It produced ELEVEN findings and exactly ONE was real
    # (distilled_sessions.taste_signals). The other ten were `closet_items.source`
    # written by storage and read by memory, or the five `raw_session_logs`
    # columns written by coaching and read by memory — which is not a defect, it
    # is a description of layered software. Writer != reader is the normal case.
    #
    # I tried to narrow it rather than delete it: "SELECT *-ed into one subsystem
    # and never keyed there, while another subsystem reads it deliberately" — the
    # exact shape of taste_signals. That rule produces SEVENTY findings, because
    # `SELECT *` is used liberally here and a storage layer touches everything.
    # Measured before shipping; worse than what it replaced.
    #
    # So there is no rule. taste_signals was found by looking, not by a heuristic
    # that generalises, and dressing one lucky hit up as a category made ten
    # non-findings look like analysis. A finding class that is 91% noise trains
    # people to skim past the 9% — which is the failure this model exists to end.
    # It survives as an ASSERTED finding in topology.py, owned and dated, because
    # "coaching should arguably consume the taste signals its own sessions
    # produce" is a design judgement and always was.

    # 3. Phantoms — read with no writer we can see.
    for key, info in sorted(columns.items()):
        if info["verdict"] == "phantom":
            out.append(
                {
                    "class": "derived-static",
                    "severity": "phantom",
                    "title": f"{key} is read but nothing writes it",
                    "detail": (
                        f"Read by {_fmt(info['read_by'])}; no production writer. Either it is "
                        "always empty, or it is populated outside this codebase."
                    ),
                    "evidence": [f"{r['file']}:{r['line']}" for r in info["readers"]][:4],
                    "subject": key,
                }
            )

    # 4. Does any subsystem read NOTHING the user produced? Derives the
    #    memory -> knowledge absence that board #80 filed as human judgement.
    readers_by_subsystem: dict[str, int] = {}
    for info in columns.values():
        for sub in info["read_by"]:
            readers_by_subsystem[sub] = readers_by_subsystem.get(sub, 0) + 1
    if not readers_by_subsystem.get("knowledge"):
        out.append(
            {
                "class": "derived-static",
                "severity": "no-feedback",
                "title": "The knowledge layer reads zero user columns",
                "detail": (
                    f"Across all {len(static['schema'])} tables, no file in services/fashion/ "
                    "reads a single user-owned column. Knowledge flows one way — corpus into the prompt — "
                    "and nothing a user says can ever shape what gets curated. This is the "
                    "machine-checkable half of the 'no memory -> knowledge feedback' gap."
                ),
                "evidence": ["services/fashion/ (no cursor-derived column reads)"],
                "subject": "knowledge",
            }
        )

    # 5. Orphan functions, prod layer only.
    orphans = [f for f in static["functions"].values() if f["verdict"] == "orphan" and f["layer"] == "prod"]
    if orphans:
        by_sub: dict[str, int] = {}
        for f in orphans:
            by_sub[f["subsystem"]] = by_sub.get(f["subsystem"], 0) + 1
        out.append(
            {
                "class": "derived-static",
                "severity": "orphan",
                "title": f"{len(orphans)} production functions are defined and never referenced",
                "detail": (
                    "Concentrated in "
                    + ", ".join(f"{k} ({v})" for k, v in sorted(by_sub.items(), key=lambda x: -x[1])[:4])
                    + ". Most sit in the dormant generation / compatibility / visualization "
                    "surfaces CLAUDE.md already marks as gated off, which is corroboration "
                    "rather than news — but the list is the current one, not a remembered one."
                ),
                "evidence": [f"{f['file']}:{f['line']} {f['name']}" for f in orphans[:6]],
                "subject": "functions",
            }
        )

    # 6. Tables production code queries that a clean deploy never creates.
    #    This is the Pinterest outage as a standing check: that bug was invisible
    #    because every database anyone touched had the tables applied by hand.
    #    Comparing what the code READS against what a deploy BUILDS finds it with
    #    no database access at all.
    unreachable = static.get("unreachable_tables") or {}
    if unreachable:
        out.append(
            {
                "class": "derived-static",
                "severity": "unreachable-table",
                "title": f"{len(unreachable)} tables are queried by production code but no deploy creates them",
                "detail": (
                    "Comparing the tables production SQL reads against the schema a clean "
                    "deploy actually builds (schema.sql + the migrations api/main.py runs + "
                    "tables created inline by application code). Each of these would raise "
                    "'relation does not exist' the moment its code path executed on a fresh "
                    "database. Some sit behind dormant feature gates, which is why nobody has "
                    "noticed — dormant is not the same as safe."
                ),
                "evidence": [f"{t} — {r['file']}:{r['line']}" for t, r in sorted(unreachable.items())],
                "subject": "schema",
            }
        )

    if static.get("unregistered_migrations"):
        out.append(
            {
                "class": "derived-static",
                "severity": "schema",
                "title": "Migrations on disk that api/main.py never runs",
                "detail": (
                    "These are not in the `migration_files` list, so a fresh database "
                    "never gets them. Anything depending on their tables works only "
                    "where someone applied them by hand."
                ),
                "evidence": static["unregistered_migrations"],
                "subject": "migrations",
            }
        )

    return out


def derive_driven(driven: dict) -> list[dict]:
    """Facts about the captured run. Scoped to it, and labelled as such."""
    out: list[dict] = []
    turns = [t for s in driven.get("sessions", []) for t in s.get("turns", [])]
    if not turns:
        return out

    # Drop reasons, tallied across the arc.
    for stage in driven.get("stages", []):
        if not stage.get("drop_reasons"):
            continue
        reasons = ", ".join(f"{k} x{v}" for k, v in sorted(stage["drop_reasons"].items()))
        out.append(
            {
                "class": "derived-driven",
                "severity": "drop",
                "title": f"stage={stage['stage']} dropped work on this arc",
                "detail": (
                    f"{reasons}. Over {stage['hits']} hits. A drop is not automatically a "
                    "bug — a gate declining is also a drop — but every one is a place where "
                    "data stopped moving."
                ),
                "evidence": [f"[PIPELINE] stage={stage['stage']}"],
                "subject": stage["stage"],
            }
        )

    # Cost.
    slow = [s for s in driven.get("stages", []) if (s.get("latency_ms_max") or 0) >= 1000]
    if slow:
        out.append(
            {
                "class": "derived-driven",
                "severity": "cost",
                "title": "Where the wall-clock actually goes",
                "detail": "; ".join(
                    f"{s['stage']} median {s['latency_ms_median']}ms / max {s['latency_ms_max']}ms"
                    for s in sorted(slow, key=lambda s: -(s.get("latency_ms_max") or 0))
                )
                + f". Slowest single turn end-to-end: {driven.get('wall_ms_max')}ms.",
                "evidence": [f"driven arc, {driven.get('turn_count')} turns"],
                "subject": "cost",
            }
        )

    # Tier-2 recall never firing across the arc.
    if turns and not any(t.get("prompt_has_episodic_recall") for t in turns):
        out.append(
            {
                "class": "derived-driven",
                "severity": "unexercised",
                "title": "Tier-2 episodic recall did not fire on any turn of this arc",
                "detail": (
                    f"Across {len(turns)} turns spanning two sessions — including a turn "
                    "explicitly phrased as a callback to the previous session — "
                    "prompt_has_episodic_recall stayed False. Tier-2 is trigger-gated, so "
                    "this may be the gate working as designed. It is NOT evidence the path "
                    "is dead: statically it is wired. It is evidence that a two-session arc "
                    "does not reach it, which is worth knowing before the Wednesday arcs."
                ),
                "evidence": ["prompt_has_episodic_recall=False on every captured turn"],
                "subject": "tier2",
            }
        )

    return out


def asserted() -> list[dict]:
    return [
        {
            "class": "asserted",
            "severity": "design",
            "title": a.title,
            "detail": a.body,
            "owner": a.owner,
            "dated": a.dated,
            "why_not_derivable": a.why_not_derivable,
            "subject": a.key,
        }
        for a in ASSERTED
    ]


def all_findings(static: dict, driven: dict) -> dict:
    return {
        "derived_static": derive_static(static),
        "derived_driven": derive_driven(driven),
        "asserted": asserted(),
    }
