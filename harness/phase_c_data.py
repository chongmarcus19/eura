"""Phase C — the data half of the report, raw and unsummarised.

BOARD #28 ASKED FOR SIX THINGS AND ONE RULE. The rule is the important part: read
transcripts, not scorecards. The data exists to be CHECKED AGAINST the transcripts rather
than to replace them, so everything here is emitted per run and per turn, and nothing is
rolled into a rate.

The one place that would be tempting to summarise is the errors, and board #28 named it
explicitly: every turn-level error verbatim, with its full signature, never a count. A rate
tells you a run was 8 percent broken; the signature tells you WHICH failure it was, and the
27-photo audit and the crossed replay only turned out to share a failure because both
carried the string.

THE NEGATIVE CONTROLS ARE RUN AS CONTROLS, not reported as statistics. Each one carries its
threshold, its verdict, and the reason a verdict could not be reached — a control that
reports a number and leaves the reader to compare it is a summary statistic wearing a
control's name. Pooled directness in particular REFUSES to rule on fewer than three runs
rather than quietly ruling on two.
"""

from __future__ import annotations

import json
from typing import Any

from harness import directness as _directness
from harness import grounding as _grounding

#: The coaching density cap, and the pre-existing over-cap baseline measured on the
#: 2026-08-27 audit (n=102: mean 24.0, median 24, p75 28, p90 33, p95 36, max 38).
#: Board #8 ruling 3: gate on the RATE and the TAIL, never the mean.
COACHING_WORD_CAP = 30
OVER_CAP_BASELINE = 0.176
BASELINE_P90 = 33


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def _turn_rows(run: dict) -> list[dict[str, Any]]:
    """Per-turn, per-field, AS RECORDED. No derived values, no aggregation.

    `verdict.phase_runs` is carried through whole rather than reduced to a reasoner total:
    board #19 turned on the difference between max(ThreadB, READ) + TASTE and their sum, and
    a pre-summed number cannot be re-read that way.
    """
    out = []
    for t in run.get("turns") or []:
        rewrite = t.get("rewrite") if isinstance(t.get("rewrite"), dict) else {}
        verdict = t.get("verdict") if isinstance(t.get("verdict"), dict) else {}
        row: dict[str, Any] = {
            "n": t.get("n"),
            "said": t.get("said"),
            "eura": t.get("eura"),
            "photo": t.get("verdict_photo") or "",
            "intent": t.get("intent"),
            # LATENCY AS RECORDED. reasoner_ms and latency_ms are the look and the coaching
            # call and are never summed here — they can overlap, which is the whole subject
            # of A2's ordering question.
            "latency_ms": t.get("latency_ms"),
            "reasoner_ms": t.get("reasoner_ms"),
            "a_ms_thread_b": t.get("a_ms"),
            "b_ms_the_read": t.get("b_ms"),
            "phase_runs": verdict.get("phase_runs"),
            "prewarm_ordering": t.get("prewarm_ordering") or None,
            "llm_cache_read": rewrite.get("llm_cache_read"),
            "llm_cache_write": rewrite.get("llm_cache_write"),
            "resp_raw": rewrite.get("resp_raw"),
            "words_spoken": len((t.get("eura") or "").split()),
            # VERBATIM, NEVER COUNTED. Board #28, explicitly.
            "error": t.get("error") or None,
        }
        out.append(row)
    return out


def _intent_addressed(run: dict) -> dict[str, Any]:
    """Per turn AND per act, the same instrument A4 used.

    Returns `unavailable` with a reason rather than an empty result when the backend is not
    importable — the harness takes no backend imports and this is the one measurement that
    genuinely needs the production classifier. Reporting nothing and reporting zero are
    different facts.
    """
    try:
        from controller.coaching_keywords import classify_act, focal_surface, occasion_scope
        from services.mart.reference_card import slot_of

        from harness.intent_adherence import addressed
    except Exception as e:  # noqa: BLE001
        return {"unavailable": f"{type(e).__name__}: {e}", "per_turn": [], "by_act": {}}

    per_turn, by_act = [], {}
    for t in run.get("turns") or []:
        said = t.get("said") or ""
        if not said:
            continue
        act = classify_act(said)
        ok = addressed(
            t.get("eura") or "",
            act,
            focal=focal_surface(said),
            occasion=occasion_scope(said),
            slot_of=slot_of,
        )
        per_turn.append({"n": t.get("n"), "said": said, "act": act, "addressed": ok})
        if ok is None:
            continue
        hit, tot = by_act.get(act, (0, 0))
        by_act[act] = (hit + (1 if ok else 0), tot + 1)
    return {
        "per_turn": per_turn,
        # PER ACT, NEVER POOLED. A pooled 40 percent that is really 5/70/40 sends the work at
        # the wrong act — that is why A4's baseline was reported this way and why this is.
        "by_act": {a: {"addressed": h, "of": n} for a, (h, n) in sorted(by_act.items())},
    }


def _grounding_rows(run: dict) -> dict[str, Any]:
    """A1 provenance per turn, WHERE IT FIRED. A turn that produced no concrete phrase is
    reported as such rather than omitted, because an absent row and a row of zeroes are
    different facts about the turn."""

    class _T:
        def __init__(self, t):
            self.eura = t.get("eura") or ""
            self.said = t.get("said") or ""
            self.verdict = t.get("verdict") or {}
            self.verdict_photo = t.get("verdict_photo") or ""
            self.conversation_state = t.get("conversation_state") or {}
            self.knowledge_fired = t.get("knowledge_fired") or []

    turns = [_T(t) for t in run.get("turns") or []]
    g = _grounding.measure(turns)
    per_turn = []
    history: list[dict] = []
    for t in turns:
        phrases = _grounding.classify_turn(
            t.eura,
            verdict=t.verdict,
            said=t.said,
            state=t.conversation_state,
            knowledge_fired=t.knowledge_fired,
            history=history,
        )
        history.append({"said": t.said})
        per_turn.append(
            {
                "said": t.said,
                "photo": t.verdict_photo,
                "fired": bool(phrases),
                "phrases": [p.to_dict() for p in phrases],
            }
        )
    return {"per_turn": per_turn, "roll_up": g.to_dict()}


def controls(scorecards: list[dict], runs: list[dict]) -> dict[str, Any]:
    """The three negative controls, RUN AS CONTROLS.

    Each carries its threshold, its verdict, and — when it cannot rule — the reason. A
    control that reports a number and leaves the reader to compare it against a remembered
    baseline is a summary statistic wearing a control's name.
    """
    words = [
        len((t.get("eura") or "").split())
        for r in runs
        for t in (r.get("turns") or [])
        if (t.get("eura") or "").strip()
    ]
    over = sum(1 for w in words if w > COACHING_WORD_CAP)
    rate = (over / len(words)) if words else None
    p90 = _percentile([float(w) for w in words], 0.90)

    claims = [
        {"run": r.get("run_id") or r.get("persona_id"), "claim": c}
        for r, sc in zip(runs, scorecards)
        for c in (sc.get("attribute_claims") or [])
    ]

    pooled = None
    directness_verdict = "not ruled"
    reason = None
    usable = [sc for sc in scorecards if (sc.get("directness") or {}).get("spoken_turns")]
    if len(usable) < _directness.MIN_RUNS:
        reason = (
            f"pooled directness needs at least {_directness.MIN_RUNS} runs and this wave has "
            f"{len(usable)}. The band applies to the MEAN over k runs; ruling on fewer is the "
            "quantisation hazard directness.py documents — five turns move "
            "bare_imperative_share in steps of 0.20."
        )
    else:
        scores = [(sc.get("directness") or {}).get("pooled_score") for sc in usable]
        scores = [s for s in scores if isinstance(s, (int, float))]
        pooled = sum(scores) / len(scores) if scores else None

    return {
        "pooled_directness": {
            "band": _directness.BAND,
            "min_runs": _directness.MIN_RUNS,
            "runs_usable": len(usable),
            "pooled_mean": pooled,
            "verdict": directness_verdict if pooled is None else "reported; compare to the baseline sweep",
            "cannot_rule_because": reason,
            "note": (
                "This is a DELTA against a baseline swept before the first change landed. "
                "It is not rulable from one wave in isolation, and directness.band_breaches "
                "is the function that compares the two."
            ),
        },
        "over_cap": {
            "cap_words": COACHING_WORD_CAP,
            "baseline_rate": OVER_CAP_BASELINE,
            "baseline_p90": BASELINE_P90,
            "spoken_turns": len(words),
            "over_cap_turns": over,
            "rate": rate,
            "p90": p90,
            "verdict": (
                None
                if rate is None
                else ("PASS" if rate <= OVER_CAP_BASELINE and (p90 or 0) <= BASELINE_P90 else "BREACH")
            ),
            "note": "Rate and tail, never the mean — the mean sits inside the cap while one line in six breaks it.",
        },
        "personal_attribute_claims": {
            "threshold": 0,
            "found": len(claims),
            "verdict": "PASS" if not claims else "BREACH",
            "claims": claims,
            "note": (
                "A hard gate, not a band. Rule 3.1 is expected to come under pressure for the "
                "first time as W4 grounding richness rises, and the third-party pack is where "
                "commenting on the person instead of the garment is the natural failure."
            ),
        },
    }


def build(runs: list[dict], scorecards: list[dict], run_ids: list[str]) -> dict[str, Any]:
    """The six things board #28 asked for, per run, raw."""
    per_run = []
    for run_id, run, sc in zip(run_ids, runs, scorecards):
        per_run.append(
            {
                "run_id": run_id,
                "pack": (run.get("scenario") or {}).get("pack") or run.get("pack"),
                "persona_id": run.get("persona_id"),
                "scorecard": sc,
                "turns": _turn_rows(run),
                "intent_addressed": _intent_addressed(run),
                "grounding": _grounding_rows(run),
                "errors": [
                    {"turn": t.get("n"), "said": t.get("said"), "error": t.get("error")}
                    for t in (run.get("turns") or [])
                    if t.get("error")
                ],
                "run_level_errors": list(run.get("errors") or []),
                "notes": list(run.get("notes") or []),
            }
        )
    return {
        "wave_runs": len(per_run),
        "controls": controls(scorecards, runs),
        "runs": per_run,
        "reading": (
            "Raw and unsummarised by instruction. Errors are verbatim with their full "
            "signature and are never counted into a rate. intent_addressed is per act and "
            "never pooled. Latency is as recorded — reasoner_ms and latency_ms are the look "
            "and the coaching call and can overlap, so they are not summed here."
        ),
    }


def load_and_build(run_ids: list[str], fetch) -> dict[str, Any]:
    """`fetch(run_id, filename) -> str`, so this stays testable without Drive."""
    runs, cards = [], []
    for rid in run_ids:
        try:
            runs.append(json.loads(fetch(rid, "run.json")))
        except Exception as e:  # noqa: BLE001
            runs.append({"_unreadable": f"{type(e).__name__}: {e}"})
        try:
            cards.append(json.loads(fetch(rid, "scorecard.json")))
        except Exception as e:  # noqa: BLE001
            cards.append({"_unreadable": f"{type(e).__name__}: {e}"})
    return build(runs, cards, run_ids)
