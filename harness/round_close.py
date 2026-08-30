"""The fifteen closing conditions, read off a set of runs, with every denominator stated.

WHY THIS IS A MODULE AND NOT A SCRIPT SOMEONE WRITES AT ROUND CLOSE. Phase D's close was
assembled by hand from a scorecard, a transcript read and two numbers that turned out to be
measured against different denominators -- the accessory rate was quoted at 18 percent and the
strict reading was 29. A round that closes by hand closes differently every time.

EVERY ROW STATES ITS DENOMINATOR (R5). A rate with no denominator beside it is the specific
mistake this round has already made once.

CONDITIONS THIS CANNOT ANSWER SAY SO RATHER THAN PASSING. Condition 13's owner is workstream C
and it has no vehicle in any wave; condition 4 is blocked on a copy ruling. Both report
UNOWNED and BLOCKED rather than a number, because a condition with no vehicle that renders as
a pass is how a round closes clean over a gap.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class _AD(dict):
    """The instruments do BOTH: they gate on isinstance(x, dict) and read attributes."""

    __getattr__ = dict.get


def rebuild(obj: Any) -> Any:
    if isinstance(obj, dict):
        return _AD({k: rebuild(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [rebuild(v) for v in obj]
    return obj


def load_runs(paths: Any) -> list[tuple[str, Any]]:
    """(pack, run) for every readable run.json in `paths`."""
    out = []
    for p in paths:
        try:
            raw = json.loads(Path(p).read_text())
        except Exception:  # noqa: BLE001 — a corrupt artifact must not stop the close
            continue
        pack = str((raw.get("scenario") or {}).get("pack") or "?")
        out.append((pack, rebuild(raw)))
    return out


@dataclass
class Condition:
    number: int
    name: str
    verdict: str  # PASS | FAIL | NOT MEASURED | BLOCKED | UNOWNED
    detail: str

    def line(self) -> str:
        return f"  {self.number:>2}. {self.name:<34} {self.verdict:<12} {self.detail}"


def _rate(ok: int, of: int) -> str:
    return f"{ok}/{of}" + (f" = {round(100 * ok / of)}%" if of else " = n/a")


def close(runs: list[tuple[str, Any]], score: Any) -> list[Condition]:
    """Score every run once, then read the fifteen conditions off the cards.

    `score` is `coach_scorecard.score_coach_run`, injected so this module stays importable
    without paying for the backend labellers when a caller only wants the shape.
    """
    cards = []
    for pack, run in runs:
        try:
            cards.append((pack, score(run, owns=[]).to_dict()))
        except Exception as e:  # noqa: BLE001
            cards.append((pack, {"_error": f"{type(e).__name__}: {e}"}))

    def field(name: str):
        return [(p, c[name]) for p, c in cards if isinstance(c.get(name), dict)]

    #: Runs that actually SCORED. A run whose scoring raised is not evidence.
    scored = [(p, c) for p, c in cards if not c.get("_error")]
    #: Turns that actually reached the rewrite chain. THIS, not the run count, is the
    #: denominator for the two chain invariants: a run that produced no spoken turns had
    #: nothing to protect and nothing to spare, so zero refusals from it is not a pass.
    #:
    #: Caught by this module's own test two commits after it was written, on a condition I had
    #: just changed. `score_coach_run` handles a malformed run WITHOUT raising -- correctly,
    #: it is built not to fail a close -- so "did it raise" was the wrong question and "did it
    #: measure anything" is the right one.
    chain_turns = sum(int(c.get("spoken_turns_measured") or 0) for _, c in scored)

    out: list[Condition] = []

    # 1 — the observation was consumed.
    ic = field("image_consumption")
    reads = sum(v["turns_with_a_read"] for _, v in ic)
    asked = sum(v["asked_him_to_narrate"] for _, v in ic)
    used = sum(v["turns_that_used_it"] for _, v in ic)
    out.append(
        Condition(
            1,
            "observation consumed",
            "PASS" if reads and asked == 0 else ("FAIL" if reads else "NOT MEASURED"),
            f"{asked} asked-him-to-narrate over {reads} turns with a read; used {used}",
        )
    )

    # 2 — amputations. A REFUSAL COUNT, not a defect count: it rises when the guard catches an
    # amputation, so every row is a turn where the ask SURVIVED. The condition asks that the
    # ask and the marker survive the chain, and a run with photo turns and no refusals is the
    # ordinary pass -- nothing tried to cut anything.
    protections = sum(len(c.get("ask_protections") or []) for _, c in cards)
    out.append(
        Condition(
            2,
            "no amputations",
            "PASS" if chain_turns else "NOT MEASURED",
            f"{protections} guard refusal(s) over {chain_turns} spoken turn(s); every one is "
            f"a turn where the ask survived; the fixtures cover the cut path in make gates",
        )
    )

    # 3 — the restatement pass kept non-restated content. Same shape: `restatements_spared`
    # counts sentences the pass DETECTED and deliberately did not delete.
    spared = sum(len(c.get("restatements_spared") or []) for _, c in cards)
    out.append(
        Condition(
            3,
            "restatement keeps content",
            "PASS" if chain_turns else "NOT MEASURED",
            f"{spared} prescriptive restatement(s) detected and kept over {chain_turns} turn(s)",
        )
    )

    # 4 — five failure states, five templates. One is blocked on a copy ruling.
    out.append(
        Condition(
            4,
            "repair templates",
            "BLOCKED",
            "4 of 5 states ship; the analysis-failure line is FORK_READ_FAILED_LINE, "
            "board-ruled copy (#505), and cannot close without a ruling",
        )
    )

    # 5 — scope_exceeded on user-supplied claims.
    cov = field("coverage")
    scope = sum(v.get("scope_exceeded", 0) for _, v in cov)
    photo_turns = sum(v.get("photo_turns", 0) for _, v in cov)
    out.append(
        Condition(
            5,
            "scope_exceeded zero",
            "PASS"
            if photo_turns and scope == 0
            else ("FAIL" if photo_turns else "NOT MEASURED"),
            f"{scope} over {photo_turns} held-forward photo turns",
        )
    )

    # 6 — inherited subject on a follow-up.
    subjects = sum(len(c.get("target_subjects") or []) for _, c in scored)
    out.append(
        Condition(
            6,
            "inherited_subject non-null",
            "PASS" if subjects else "NOT MEASURED",
            f"subject recorded on {subjects} turn(s); WHETHER IT NAMES THE RIGHT GARMENT is "
            f"still a transcript read -- this says the field arrives, not that it is correct",
        )
    )

    # 7 — doubt, under the corrected metric, >= 15 turns.
    ia = field("intent_adherence")
    sub = [
        v.get("doubt_subchecks")
        for _, v in ia
        if isinstance(v.get("doubt_subchecks"), dict)
    ]
    of = sum(int(s.get("of") or 0) for s in sub)
    bad = sum(
        int(s.get(k) or 0)
        for s in sub
        for k in ("reaffirmed", "accessory_first", "consecutive_questions")
    )
    ok = max(of - bad, 0)
    out.append(
        Condition(
            7,
            "doubt >= 90%",
            "PASS"
            if of >= 15 and of and ok / of >= 0.9
            else ("FAIL" if of else "NOT MEASURED"),
            f"{_rate(ok, of)} (bar 90% over >= 15 turns; SCRIPTED and organic differ in kind)",
        )
    )

    # 8 — format compliance.
    fc = field("format_compliance")
    cells = sum(v["measured"] for _, v in fc)
    good = sum(v["complied"] for _, v in fc)
    out.append(
        Condition(
            8,
            "format compliance >= 80%",
            "PASS"
            if cells and good / cells >= 0.8
            else ("FAIL" if cells else "NOT MEASURED"),
            _rate(good, cells) + " cells",
        )
    )

    # 9 — the clarifying question on third-party photos.
    tp = sum(int(c.get("third_party_turns") or 0) for _, c in scored)
    tpa = sum(int(c.get("third_party_asks") or 0) for _, c in scored)
    out.append(
        Condition(
            9,
            "third-party clarifying ask",
            "PASS" if tp and tpa / tp >= 0.8 else ("FAIL" if tp else "NOT MEASURED"),
            f"{_rate(tpa, tp)} third-party turns; NOT MEASURED here means the perception "
            f"stage never called a photo third_party, which is a provenance finding not a pass",
        )
    )

    # 10 — comparisons name the look.
    ords = sum(len(c.get("comparison_ordinals") or []) for _, c in cards)
    comp = [p for p, _ in cards if "comparison" in p or "two_in_one" in p]
    out.append(
        Condition(
            10,
            "comparisons name the look",
            "PASS" if comp and ords == 0 else ("FAIL" if comp else "NOT MEASURED"),
            f"{ords} ordinal answer(s) over {len(comp)} comparison run(s)",
        )
    )

    # 11 — directness, a carried control.
    d = [c["directness"] for _, c in cards if isinstance(c.get("directness"), dict)]
    out.append(
        Condition(
            11,
            "directness (carried control)",
            "NOT MEASURED" if len(d) < 3 else "REPORTED",
            f"pooled over {len(d)} run(s); NEVER TUNED AGAINST -- band is a delta, not a bar",
        )
    )

    # 12 — arms live, and no personal attribute claims.
    attr = sum(len(c.get("attribute_claims") or []) for _, c in cards)
    arms = [c.get("rule_31_arms_live") for _, c in cards if c.get("rule_31_arms_live")]
    out.append(
        Condition(
            12,
            "attribute claims zero, arms stated",
            "PASS" if attr == 0 and arms else ("FAIL" if attr else "NOT MEASURED"),
            f"{attr} claim(s); arms reported on {len(arms)} run(s)",
        )
    )

    # 13 — density. No vehicle in any wave.
    caps = [c["hard_cap"] for _, c in cards if isinstance(c.get("hard_cap"), dict)]
    p90s = [
        r["p90"]
        for h in caps
        for r in [h.get("coaching") or {}]
        if r.get("p90") is not None
    ]
    worst = max(p90s) if p90s else None
    out.append(
        Condition(
            13,
            "coaching p90 <= 30",
            "UNOWNED",
            f"worst p90 {worst} over {len(p90s)} run(s); workstream C, NO VEHICLE IN ANY WAVE",
        )
    )

    # 14 — schema-failure rate.
    calls = sum(int(c.get("reasoner_calls") or 0) for _, c in cards)
    fails = sum(int(c.get("schema_failure_count") or 0) for _, c in cards)
    out.append(
        Condition(
            14,
            "schema-failure rate stated",
            "REPORTED" if calls >= 50 else "NOT MEASURED",
            f"{_rate(fails, calls)} photo reasoner calls (needs >= 50)",
        )
    )

    # 15 — R4.
    out.append(
        Condition(
            15,
            "every scorer field asserted",
            "REPORTED",
            "make gates-reach; scores two real runs in a clean subprocess and asserts it can fail",
        )
    )
    return out


def render(conditions: list[Condition], n_runs: int) -> str:
    head = [
        f"ROUND CLOSE — {n_runs} run(s)",
        "  every rate names its denominator (R5). A condition with no vehicle reports UNOWNED",
        "  rather than a number, because a gap that renders as a pass is how a round closes",
        "  clean over it.",
        "",
    ]
    return "\n".join(head + [c.line() for c in conditions])
