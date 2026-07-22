"""Conviction tiers, derived by RUNNING the ranking functions.

WHY NOT JUST WRITE THE TABLE DOWN
Board #80 asked for a conviction callout with the tier table and "the asymmetry —
the SAME 0.75 term ranks CORE on the positive path and LEAN on the avoid path."
Transcribing that would have shipped a wrong claim: a 0.75 *conversation* term
ranks `medium` on BOTH paths. The floor in `positive_confidence` keys off the
SOURCE, not the number, and applies only to onboarding-quiz and Pinterest terms.

The asymmetry is real and sharper than the summary suggested — a Pinterest term
is a core positive at 0.85 while the same evidence is only a soft lean at 0.50 as
an avoid — but you only get that by executing the code. So this module executes
it. The callout in the artifact is a computed table, and if someone retunes the
thresholds the artifact changes with them.
"""

from __future__ import annotations

from services.taste import confidence as C

# Every source the tier system knows about, at one and two mentions — enough to
# show both the growth curve and the floor.
_SOURCES = [
    (C.SOURCE_CONVERSATION, "user said it, in their own words"),
    (C.SOURCE_REJECTION, "user rejected something concrete"),
    (C.SOURCE_ONBOARDING_QUIZ, "deliberately picked at onboarding"),
    (C.SOURCE_PINTEREST, "inferred from pinning behaviour"),
    (None, "legacy row, no sidecar"),
]


def probe() -> dict:
    rows = []
    for source, gloss in _SOURCES:
        for mentions in (1, 2, 3):
            meta = {"source": source, "mentions": mentions}
            avoid_conf = C.stored_confidence(meta)
            positive_conf = C.positive_confidence(meta)
            avoid = C.rank_terms(["term"], {"term": meta})
            positive = C.rank_positive_terms(["term"], {"term": meta})
            avoid_tier = avoid[0][1] if avoid else "dropped"
            positive_tier = positive[0][1] if positive else "dropped"
            rows.append(
                {
                    "source": source or "(none)",
                    "gloss": gloss,
                    "mentions": mentions,
                    "avoid_confidence": round(avoid_conf, 2),
                    "avoid_tier": avoid_tier,
                    "positive_confidence": round(positive_conf, 2),
                    "positive_tier": positive_tier,
                    "asymmetric": avoid_tier != positive_tier,
                }
            )

    return {
        "thresholds": {
            "high_min": C.TIER_HIGH_MIN,
            "medium_min": C.TIER_MEDIUM_MIN,
        },
        "tiers": [
            {"tier": "high", "range": f">= {C.TIER_HIGH_MIN}", "meaning": "non-negotiable / core"},
            {
                "tier": "medium",
                "range": f"{C.TIER_MEDIUM_MIN} - {C.TIER_HIGH_MIN}",
                "meaning": "soft lean / considering",
            },
            {"tier": "low", "range": f"< {C.TIER_MEDIUM_MIN}", "meaning": "not rendered at all"},
        ],
        "matrix": rows,
        "asymmetry": _describe_asymmetry(rows),
        "floor_sources": sorted(C.POSITIVE_FLOOR_SOURCES),
    }


def _describe_asymmetry(rows: list[dict]) -> dict:
    """State the asymmetry from the computed rows, never from memory."""
    asym = [r for r in rows if r["asymmetric"]]
    if not asym:
        return {"exists": False, "summary": "No source ranks differently across the two paths."}
    widest = max(asym, key=lambda r: r["positive_confidence"] - r["avoid_confidence"])
    return {
        "exists": True,
        "cases": asym,
        "widest": widest,
        "summary": (
            f"A {widest['source']} term at {widest['mentions']} mention(s) is "
            f"{widest['positive_tier'].upper()} ({widest['positive_confidence']}) as a positive "
            f"but only {widest['avoid_tier'].upper()} ({widest['avoid_confidence']}) as an avoid. "
            "Eura trusts what you are drawn to more readily than what she infers you dislike. "
            "Note the split is by SOURCE, not by number: a conversation-stated 0.75 term is "
            "the same tier on both paths."
        ),
    }
