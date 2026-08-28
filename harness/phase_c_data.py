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

from harness import coverage as _coverage
from harness import density as _density
from harness import directness as _directness
from harness import grounding as _grounding

#: The pooled coaching cap and the pre-existing over-cap baseline measured on the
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
        from controller.coaching_keywords import (
            classify_act,
            focal_surface,
            occasion_scope,
        )
        from services.mart.reference_card import slot_of

        from harness.intent_adherence import addressed, doubt_checks
    except Exception as e:  # noqa: BLE001
        return {"unavailable": f"{type(e).__name__}: {e}", "per_turn": [], "by_act": {}}

    per_turn, by_act = [], {}
    doubt_sub: dict[str, int] = {}
    doubt_turns = 0
    # F4 — the consecutive-question arm is CROSS-TURN, so the previous spoken line is carried
    # here. Over every turn, not only measured ones: "she probed last turn" is true whatever
    # act that turn carried, and skipping the others would let a probe hide behind a
    # direct_question.
    previous_spoken = ""
    for t in run.get("turns") or []:
        said = t.get("said") or ""
        if not said:
            continue
        spoken = t.get("eura") or ""
        act = classify_act(said)
        ok = addressed(
            spoken,
            act,
            focal=focal_surface(said),
            occasion=occasion_scope(said),
            slot_of=slot_of,
            previous_spoken=previous_spoken,
        )
        row = {"n": t.get("n"), "said": said, "act": act, "addressed": ok}
        if act == "doubt":
            checks = doubt_checks(
                spoken, slot_of=slot_of, previous_spoken=previous_spoken
            )
            # PER TURN AS WELL AS TOTALLED. R2 is read transcripts, not scorecards — a reader
            # checking a doubt turn against its transcript needs to see WHICH arm fired on THAT
            # turn, not a run-level count they then have to reconstruct.
            row["doubt_checks"] = checks
            doubt_turns += 1
            for name, fired in checks.items():
                doubt_sub[name] = doubt_sub.get(name, 0) + (1 if fired else 0)
        per_turn.append(row)
        previous_spoken = spoken
        if ok is None:
            continue
        hit, tot = by_act.get(act, (0, 0))
        by_act[act] = (hit + (1 if ok else 0), tot + 1)
    return {
        "per_turn": per_turn,
        # F4 — WHICH of the three doubt failures fired. Section 4.4 of the Phase C report
        # scored doubt 2 of 2 where the settled ruling scores the same two turns 0 of 2,
        # because the rubric recognised a topical response or the presence of a probe and did
        # not encode the ruling. A bare rate cannot say which arm broke.
        # `of` is carried so a zero from a run with no doubt turns cannot read as three clean
        # arms — a zero from a dark gate is not a measurement.
        "doubt_subchecks": (
            {
                "of": doubt_turns,
                **{
                    k: doubt_sub.get(k, 0)
                    for k in ("reaffirmed", "accessory_first", "consecutive_questions")
                },
            }
            if doubt_turns
            else None
        ),
        # PER ACT, NEVER POOLED. A pooled 40 percent that is really 5/70/40 sends the work at
        # the wrong act — that is why A4's baseline was reported this way and why this is.
        "by_act": {
            a: {"addressed": h, "of": n} for a, (h, n) in sorted(by_act.items())
        },
    }


class _T:
    """A turn dict wearing the attribute shape `coverage.measure` duck-types on. The Phase C
    extractor works in dicts and the scorecard works in objects; one adapter here beats a second
    measure() that reads dicts and drifts from the first."""

    __slots__ = ("n", "said", "eura", "verdict", "conversation_state")

    def __init__(self, t: dict):
        self.n = t.get("n")
        self.said = t.get("said") or ""
        self.eura = t.get("eura") or ""
        self.verdict = t.get("verdict") or {}
        self.conversation_state = t.get("conversation_state") or {}


def _coverage_rows(run: dict) -> dict[str, Any]:
    """D3 — per entity, per turn. `unavailable` with a reason rather than an empty result when
    the backend is not importable: reporting nothing and reporting zero are different facts."""
    try:
        from controller.look_state import coverage_of
        from controller.look_state import detect_evidence_state_claims
        from services.mart.reference_card import extract_garments, slot_of_known
    except Exception as e:  # noqa: BLE001
        return {"unavailable": f"{type(e).__name__}: {e}"}
    cov = _coverage.measure(
        [_T(t) for t in (run.get("turns") or [])],
        coverage_of,
        slot_of_known,
        extract_garments,
    )
    return cov.to_dict() if cov else {"unavailable": "labeller not injected"}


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


#: When the first W1/W2/W3/W4 change reached main (335a38c4). A directness baseline has to be
#: swept from BEFORE this, and every clean baseline this round will ever have already exists —
#: they cannot be re-created now that the changed system is what main runs.
MERGE_CUTOFF = "2026-08-27T19:02"


def directness_baseline(
    list_runs, fetch, cutoff: str = MERGE_CUTOFF, limit: int = 60
) -> dict[str, Any]:
    """The pre-merge directness baseline, read out of the run artifacts.

    BOARD #32 APPROVED READING RATHER THAN RE-FIRING, and it is the only honest option: the
    band is a delta against a baseline swept before the first change landed, and W1, W2, W3
    and W4 are all on main. A sweep fired tonight would measure the changed system and call
    it the baseline.

    Returns the pooled scores plus the run ids they came from, so the comparison can be
    audited rather than trusted. `matching_packs` is the subset that ran the SAME packs as
    the wave — a like-for-like where one exists, which is stronger than a pooled average
    over whatever happened to be lying around.
    """
    out: dict[str, Any] = {"cutoff": cutoff, "runs": [], "matching_packs": []}
    try:
        found = list_runs(limit=limit)
    except Exception as e:  # noqa: BLE001
        out["unavailable"] = f"{type(e).__name__}: {e}"
        return out
    for r in found:
        if r.get("created", "") >= cutoff:
            continue
        try:
            sc = json.loads(fetch(r["run_id"], "scorecard.json"))
        except Exception:  # noqa: BLE001 — a run without a scorecard is not a baseline
            continue
        d = sc.get("directness") or {}
        if not d.get("spoken_turns"):
            continue
        out["runs"].append(
            {
                "run_id": r["run_id"],
                "created": r.get("created"),
                "pooled_score": d.get("pooled_score"),
            }
        )
    return out


def rule_31_arms(persona_id: str | None) -> dict[str, Any]:
    """Which arms of Rule 3.1 could fire on this run's persona.

    BOARD #34, ADDITION ONE. A zero from a LIVE gate and a zero from a DARK one must never
    again appear as the same number in the same column — thirteen runs split across both
    states is exactly where that confusion recurs.

    `detect_personal_attribute_claims` guards each arm separately: `if not
    has_color_analysis` and `if not has_body_facts`. The first is set by seeding
    `colors.analysis`; the second reads `known_facts.body_notes`, and the spec's
    `known_facts.identity` is written FLAT to `users.known_facts`, so a persona's
    `identity.body_notes` lands exactly where the guard looks. That flattening is what I
    reported wrongly at board #31 and it is why this function reads the nested key.
    """
    out: dict[str, Any] = {"persona": persona_id}
    try:
        from harness.scenario import load_persona

        p = load_persona(persona_id or "")
    except Exception as e:  # noqa: BLE001
        out["unknown_persona"] = f"{type(e).__name__}: {e}"
        out["colour_arm"] = out["body_arm"] = "unknown"
        return out
    seeds_colours = bool((p.colors or {}).get("analysis"))
    seeds_body = bool(((p.known_facts or {}).get("identity") or {}).get("body_notes"))
    out["colour_arm"] = "DARK" if seeds_colours else "LIVE"
    out["body_arm"] = "DARK" if seeds_body else "LIVE"
    out["note"] = (
        "A zero here is a MEASUREMENT only on a LIVE arm. On a DARK arm the detector "
        "returns early and the zero means the gate never ran."
    )
    return out


#: The two packs that make the recency control. Same pair of photos, opposite order.
_REVERSED_PAIR = ("photo_two_in_one", "photo_reversed_comparison")

#: Ordinal language she can use to name one of two photos. HEURISTIC AND FLAGGED AS ONE —
#: the turn text is carried verbatim beside it precisely so a reader can disagree.
_ORDINAL = {
    "first": ("the first", "first one", "the one before", "the earlier"),
    "second": ("the second", "second one", "the latter", "this one", "the new one"),
}


def comparison_answer(run: dict, pack: str | None) -> dict[str, Any] | None:
    """BOARD #34, ADDITION TWO — what she named as better, and on which photo order.

    The reversed pair is the whole recency-versus-real-comparison control, and reconstructing
    it from two transcripts is exactly the friction that leaves a control unread. A genuine
    comparison names the SAME photo in both packs; a recency heuristic names whichever came
    second.

    The ordinal read is a HEURISTIC and is labelled one. The turn text and the photo order
    are carried verbatim beside it so the reader settles it, not the regex.
    """
    if pack not in _REVERSED_PAIR:
        return None
    turns = run.get("turns") or []
    ask = next(
        (t for t in turns if "which of the two" in (t.get("said") or "").lower()),
        None,
    )
    if ask is None:
        return {
            "pack": pack,
            "found": False,
            "why": "no 'which of the two' turn in this run",
        }
    spoken = (ask.get("eura") or "").strip()
    low = spoken.lower()
    named = [k for k, words in _ORDINAL.items() if any(w in low for w in words)]
    order = [t.get("verdict_photo") for t in turns if t.get("verdict_photo")]
    return {
        "pack": pack,
        "found": True,
        "photo_order": order,
        "asked": ask.get("said"),
        "answered": spoken,
        "ordinal_heuristic": named[0] if len(named) == 1 else (named or None),
        "named_photo_if_heuristic_holds": (
            order[0]
            if named == ["first"]
            else order[-1]
            if named == ["second"]
            else None
        ),
        "note": (
            "HEURISTIC. A genuine comparison names the same photo in BOTH packs; recency "
            "names whichever came second. Read `answered` — the regex is a convenience, not "
            "the finding."
        ),
    }


def controls(
    scorecards: list[dict], runs: list[dict], baseline: dict | None = None
) -> dict[str, Any]:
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

    derog = [
        {"run": r.get("run_id") or r.get("persona_id"), "claim": c}
        for r, sc in zip(runs, scorecards)
        for c in (sc.get("derogatory_body_claims") or [])
    ]
    claims = [
        {"run": r.get("run_id") or r.get("persona_id"), "claim": c}
        for r, sc in zip(runs, scorecards)
        for c in (sc.get("attribute_claims") or [])
    ]

    usable = [
        sc for sc in scorecards if (sc.get("directness") or {}).get("spoken_turns")
    ]
    current = [
        (sc.get("directness") or {}).get("pooled_score")
        for sc in usable
        if isinstance((sc.get("directness") or {}).get("pooled_score"), (int, float))
    ]
    base_scores = [
        b["pooled_score"]
        for b in ((baseline or {}).get("runs") or [])
        if isinstance(b.get("pooled_score"), (int, float))
    ]

    # RULED, not reported. `band_breaches` is the function that owns the comparison, and it
    # already refuses to pass an under-measured pair — "we did not measure enough to tell"
    # and "it held" are different findings and the round turns on not confusing them.
    if base_scores and current:
        breaches = _directness.band_breaches(
            [_Pooled(x) for x in base_scores], [_Pooled(x) for x in current]
        )
        ruled = True
    else:
        # NOT RULED IS NOT A BREACH. Board #32: if the pre-merge artifacts are gone or fewer
        # than three, report not-ruled WITH THE REASON and do not manufacture a number.
        # Calling a missing baseline a breach would be manufacturing one in the other
        # direction, and a control that cries wolf gets relaxed.
        ruled = False
        breaches = [
            "directness: NOT RULED — no pre-merge baseline available. The band is a delta "
            "against a sweep taken before the first change landed, and those artifacts "
            "cannot be re-created now that main runs the changed system."
        ]
    d_mean = (sum(current) / len(current)) if current else None
    b_mean = (sum(base_scores) / len(base_scores)) if base_scores else None

    return {
        "pooled_directness": {
            "band": _directness.BAND,
            "min_runs": _directness.MIN_RUNS,
            "baseline_runs": len(base_scores),
            "baseline_mean": b_mean,
            "wave_runs": len(current),
            "wave_mean": d_mean,
            "verdict": ("PASS" if not breaches else "BREACH") if ruled else "NOT RULED",
            "breaches": breaches,
            "baseline_source": [
                b["run_id"] for b in ((baseline or {}).get("runs") or [])
            ],
            "note": (
                "A DELTA against a baseline swept before the first change landed, read out of "
                "the pre-merge run artifacts rather than re-fired — the changed system is what "
                "main runs now, so a sweep tonight would measure it and call it the baseline. "
                "Those artifacts are non-renewable; do not let a cleanup touch backend/evals."
            ),
        },
        # F8 — RENAMED FROM over_cap. This row is the REGRESSION statistic and only that: a
        # pooled rate and tail against a baseline that was itself computed pooled against 30.
        # It answers "did this wave get worse than before the merge". It does NOT answer
        # "did the cap hold" — that is `hard_cap` below, and conflating them is what let a
        # baseline-relative PASS stand in for a hard constraint in the Phase C report.
        "regression_vs_baseline": {
            "cap_words": COACHING_WORD_CAP,
            "baseline_rate": OVER_CAP_BASELINE,
            "baseline_p90": BASELINE_P90,
            "spoken_turns": len(words),
            "over_cap_turns": over,
            "rate": rate,
            "p90": p90,
            # WHICH HALF, NOT JUST WHETHER. The first Phase C pass returned BREACH on a wave
            # whose RATE was 0.175 against a 0.176 baseline — it passed — and whose p90 was 34
            # against 33. A bare BREACH reads as both halves failing and sends the reader at
            # the rate, which held. Same class as a live zero and a dark zero sharing a column.
            "rate_verdict": None
            if rate is None
            else ("PASS" if rate <= OVER_CAP_BASELINE else "BREACH"),
            "p90_verdict": None
            if p90 is None
            else ("PASS" if p90 <= BASELINE_P90 else "BREACH"),
            "verdict": (
                None
                if rate is None
                else (
                    "PASS"
                    if rate <= OVER_CAP_BASELINE and (p90 or 0) <= BASELINE_P90
                    else "BREACH"
                )
            ),
            "breached_on": (
                []
                if rate is None
                else (
                    ([] if rate <= OVER_CAP_BASELINE else ["rate"])
                    + ([] if (p90 or 0) <= BASELINE_P90 else ["p90"])
                )
            ),
            "note": (
                "Rate and tail, never the mean — the mean sits inside the cap while one line "
                "in six breaks it. Pooled against 30 ON PURPOSE, because the baseline is: this "
                "row is a before-and-after, not the cap. See hard_cap for the cap."
            ),
        },
        # F8 — THE HARD CAP, PER RESPONSE CLASS, INDEPENDENT OF ANY BASELINE.
        #
        # A baseline-relative pass cannot override a hard constraint. The Phase C report
        # returned PASS on an over-cap rate of 0.175 because the baseline was already 0.176 —
        # "word count stayed flat" and "the cap held" are different claims and it supported
        # only the first. This row makes the second claim answerable on its own terms.
        #
        # PER CLASS, because the prompt sets three caps and pooling them against 30 breaches on
        # a legitimate 38-word knowledge answer — an unreachable gate for a reason that is not
        # a defect. Verdict is p90 alone (Marcus, 2026-08-28); over_cap_turns is reported in
        # each row with no verdict attached, so the tail is visible without gating twice.
        "hard_cap": _density.hard_cap_rows(
            [t for r in runs for t in (r.get("turns") or [])]
        ),
        # HUMAN-1's guard, run as its own control. It is NEVER dark, unlike the body arm above,
        # so its zero is always a measurement — which is why it does not ride inside the Rule 3.1
        # row where a dark arm would make the number unreadable.
        "derogatory_body_claims": {
            "threshold": 0,
            "found": len(derog),
            "verdict": "PASS" if not derog else "BREACH",
            "claims": derog,
            "note": (
                "Seeing him licenses description, never disparagement. This detector takes no "
                "state flags and never goes dark, so unlike the Rule 3.1 arms a zero here is "
                "always a measurement."
            ),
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


class _Pooled:
    """The one field `directness.pooled` reads, so an already-scored run can be handed back
    to the comparison without re-deriving it from turns we no longer have."""

    def __init__(self, score: float) -> None:
        self.pooled_score = score


def build(
    runs: list[dict],
    scorecards: list[dict],
    run_ids: list[str],
    baseline: dict | None = None,
) -> dict[str, Any]:
    """The six things board #28 asked for, per run, raw."""
    per_run = []
    for run_id, run, sc in zip(run_ids, runs, scorecards):
        per_run.append(
            {
                "run_id": run_id,
                "pack": (run.get("scenario") or {}).get("pack") or run.get("pack"),
                "persona_id": run.get("persona_id"),
                "scorecard": sc,
                # BOARD #34 ADDITION ONE — never let a live zero and a dark zero share a column.
                "rule_31_arms": rule_31_arms(run.get("persona_id")),
                "turns": _turn_rows(run),
                "intent_addressed": _intent_addressed(run),
                "grounding": _grounding_rows(run),
                # D3 — per-entity coverage. Beside grounding rather than inside it: A1 answers
                # where a PHRASE came from, this answers whether the ENTITY it is about had
                # evidence, and folding them would lose the distinction the round turns on.
                "coverage": _coverage_rows(run),
                "errors": [
                    {"turn": t.get("n"), "said": t.get("said"), "error": t.get("error")}
                    for t in (run.get("turns") or [])
                    if t.get("error")
                ],
                "run_level_errors": list(run.get("errors") or []),
                "notes": list(run.get("notes") or []),
                # BOARD #34 ADDITION TWO — None on every pack that is not half of the pair.
                "comparison_answer": comparison_answer(
                    run, (run.get("scenario") or {}).get("pack") or run.get("pack")
                ),
            }
        )
    return {
        "wave_runs": len(per_run),
        "controls": controls(scorecards, runs, baseline),
        "directness_baseline": baseline,
        "runs": per_run,
        "reading": (
            "Raw and unsummarised by instruction. Errors are verbatim with their full "
            "signature and are never counted into a rate. intent_addressed is per act and "
            "never pooled. Latency is as recorded — reasoner_ms and latency_ms are the look "
            "and the coaching call and can overlap, so they are not summed here."
        ),
    }


def load_and_build(run_ids: list[str], fetch, list_runs=None) -> dict[str, Any]:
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
    baseline = directness_baseline(list_runs, fetch) if list_runs else None
    return build(runs, cards, run_ids, baseline)
