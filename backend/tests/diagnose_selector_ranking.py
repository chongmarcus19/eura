"""
Round 10b — Knowledge Selector Ranking Diagnostic (measurement only).

Dumps per-field score breakdowns for direct-definition queries to find out
WHY a canonical entry (the one actually about the trend) loses to an
adjacent entry. Determines which root cause fix applies in Round 11:

  case 1 (data)      — canonical entry isn't tagged with the entity term
  case 2 (overlap)   — canonical scored on entity but adjacent scored on
                       MORE tags and won on volume
  case 3 (tiebreak)  — canonical tied or won but got dropped by sort / cap
  case 4 (gate)      — canonical removed by a pre-scoring filter

No production behavior change. _score_entry(explain=True) is opt-in
diagnostic scaffolding; production paths never set the flag.

Usage:
    cd backend && python tests/diagnose_selector_ranking.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.fashion.knowledge_selector import (  # noqa: E402
    _allowed_actionability_levels,
    _allowed_coaching_surfaces,
    _derive_coaching_moment,
    _extract_keywords,
    _normalize,
    _score_entry,
    _user_taste_directions,
)
from services.fashion.knowledge_store import get_entries  # noqa: E402

# (query, canonical_rule_slug, label)
QUERIES = [
    ("what is gorpcore", "gorpcore_lifecycle_2022", "trend"),
    ("what is quiet luxury", "quiet_luxury_phase_shift_and_exclusivity_mechanism", "trend"),
    ("what is japanese americana", "japanese_americana_aesthetic_framework_decode", "trend/aesthetic"),
    ("what is raw denim", "raw_denim_personal_patina_mechanism", "trend/fabric"),
    # Control: very specific surfaces_when point at exactly one entry.
    (
        "how do I keep my shirt tucked",
        "underwear_tuck_friction_separation_mechanism",
        "CONTROL — expected to land canonical first",
    ),
]

CAP = 3
TOP_N_TO_SHOW = 8


def _context_for(query: str) -> dict:
    """Mirror the production coaching context for a fashion_question turn."""
    return {
        "transcript": query,
        "modality": "text",
        "_primary_intent": "fashion_question",
        "current_state": "idle",
        "occasion": None,
        "taste_identity": {},
        "camera_active": False,
        "coaching_moment": None,
    }


def _score_one(query: str, entries: list[dict]) -> tuple[list[tuple[float, dict, dict]], dict]:
    """Score every entry. Returns (ranked, meta) where ranked = list of
    (score, breakdown, entry) sorted desc; meta = top-of-function context
    (extracted focal term, pre-scoring filters that ran)."""
    ctx = _context_for(query)
    coaching_moment = ctx.get("coaching_moment") or _derive_coaching_moment(ctx)
    allowed_act = _allowed_actionability_levels(coaching_moment)
    allowed_surfaces = _allowed_coaching_surfaces(ctx.get("current_state"))
    transcript_keywords = _extract_keywords(query)
    occasion = _normalize(ctx.get("occasion"))
    user_taste_directions = _user_taste_directions(ctx.get("taste_identity"))

    scored: list[tuple[float, dict, dict]] = []
    filter_counts: dict[str, int] = {}
    for entry in entries:
        score, bd = _score_entry(
            entry=entry,
            transcript_keywords=transcript_keywords,
            allowed_act=allowed_act,
            allowed_surfaces=allowed_surfaces,
            coaching_moment=coaching_moment,
            occasion=occasion,
            user_taste_directions=user_taste_directions,
            current_state=ctx.get("current_state"),
            explain=True,
        )
        if bd.get("filtered"):
            reason = str(bd["filtered"]).split(":", 1)[0]
            filter_counts[reason] = filter_counts.get(reason, 0) + 1
        scored.append((score, bd, entry))

    scored.sort(key=lambda triple: triple[0], reverse=True)
    meta = {
        "transcript_keywords": sorted(transcript_keywords),
        "coaching_moment": coaching_moment,
        "allowed_actionability": sorted(allowed_act),
        "filter_counts": filter_counts,
    }
    return scored, meta


def _format_overlap(bd: dict) -> str:
    overlap = sorted(bd.get("keyword_overlap") or ())
    total = bd.get("entry_keywords_total", 0)
    if not overlap:
        return f"(no keyword overlap; entry_keywords={total})"
    return f"overlap={overlap} | overlap/{total} = {bd.get('keyword_score', 0):.3f}"


def _format_breakdown_row(rank: int, score: float, bd: dict, entry: dict) -> str:
    rule = entry.get("rule", "?")
    domain = bd.get("domain") or entry.get("domain") or "?"
    overlap = sorted(bd.get("keyword_overlap") or ())
    total = bd.get("entry_keywords_total", 0)
    kw_str = f"kw=({len(overlap)}/{total})" if total else "kw=(0/0)"
    fact = bd.get("filtered")
    if fact:
        return f"  {rank:>3}  {score:>5.3f}  {rule:<55} FILTERED:{fact}"
    parts = [
        kw_str,
        f"domain={domain}({bd.get('domain_boost', 1.0):.2f})",
        f"conf={bd.get('confidence', '?')}({bd.get('confidence_weight', 1.0):.2f})",
    ]
    if bd.get("taste_match"):
        parts.append(f"taste={bd.get('taste_boost', 1.0):.2f}")
    if bd.get("surface_mismatch"):
        parts.append(f"surf_pen={bd.get('surface_penalty', 1.0):.2f}")
    if bd.get("actionability_bias", 1.0) != 1.0:
        parts.append(f"act_bias={bd.get('actionability_bias', 1.0):.2f}")
    breakdown = " ".join(parts)
    return f"  {rank:>3}  {score:>5.3f}  {rule:<55} {breakdown}"


def _entry_raw_fields(entry: dict) -> str:
    """Show the fields the selector reads from on the canonical entry —
    so we can see whether it's even tagged with the entity term."""
    fields = ("type", "domain", "confidence", "actionability_level", "coaching_surface")
    out = []
    for f in fields:
        v = entry.get(f)
        if v is not None:
            out.append(f"{f}={v!r}")
    sw = entry.get("surfaces_when") or []
    out.append(f"surfaces_when={sw}")
    pk = entry.get("_precomputed_keywords") or set()
    out.append(f"_precomputed_keywords={sorted(pk)}")
    return "\n   ".join(out)


def main() -> int:
    entries = get_entries()
    print(f"\nCorpus: {len(entries)} entries loaded\n")
    rule_index = {e.get("rule"): e for e in entries}

    for query, canonical_rule, label in QUERIES:
        print("=" * 78)
        print(f'QUERY: "{query}"  [{label}]')
        if canonical_rule not in rule_index:
            print(f"  ERROR — canonical rule {canonical_rule!r} not found in corpus")
            continue
        canonical_entry = rule_index[canonical_rule]

        scored, meta = _score_one(query, entries)

        print(f"  focal_term_extracted: transcript_keywords={meta['transcript_keywords']}")
        print(f"  coaching_moment: {meta['coaching_moment']}  allowed_act={meta['allowed_actionability']}")
        print(f"  pre_scoring_filters: {meta['filter_counts'] or 'none ran'}")
        print(f"  cap: N={CAP}")
        print()
        print(f"  RANKED CANDIDATES (top {TOP_N_TO_SHOW} of {sum(1 for s, _, _ in scored if s > 0)} scoring):")
        print(f"  {'rank':>3}  {'score':>5}  {'entry_id':<55} matched_fields")
        print(f"  {'----':>3}  {'-----':>5}  {'-' * 55}  {'-' * 40}")
        for i, (score, bd, entry) in enumerate(scored[:TOP_N_TO_SHOW], start=1):
            print(_format_breakdown_row(i, score, bd, entry))

        # Find canonical's rank
        canonical_rank = None
        canonical_score = None
        canonical_bd = None
        for i, (score, bd, entry) in enumerate(scored, start=1):
            if entry.get("rule") == canonical_rule:
                canonical_rank = i
                canonical_score = score
                canonical_bd = bd
                break

        if canonical_rank is None:
            print(f"\n  CANONICAL ({canonical_rule}) — NOT FOUND in scored list (suspect pre-scoring filter)")
        else:
            print()
            tag = "(in top 8 above)" if canonical_rank <= TOP_N_TO_SHOW else "(outside top 8, shown below)"
            print(f"  CANONICAL ({canonical_rule}): rank={canonical_rank}  score={canonical_score:.3f}  {tag}")
            print(f"   {_format_overlap(canonical_bd)}")
            if canonical_bd.get("filtered"):
                print(f"   FILTERED: {canonical_bd['filtered']}")
            else:
                d = canonical_bd
                print(
                    f"   contributions: keyword={d.get('keyword_score', 0):.3f}"
                    f" × domain={d.get('domain_boost', 1.0):.2f}"
                    f" × confidence={d.get('confidence_weight', 1.0):.2f}"
                    f" × taste={d.get('taste_boost', 1.0):.2f}"
                    f" × act_bias={d.get('actionability_bias', 1.0):.2f}"
                    f" × surf_pen={d.get('surface_penalty', 1.0):.2f}"
                    f" = {d.get('final', 0):.3f}"
                )

        print()
        print(f"  CANONICAL ENTRY RAW FIELDS ({canonical_rule}):")
        print(f"   {_entry_raw_fields(canonical_entry)}")

        in_prompt = [entry.get("rule") for sc, _, entry in scored[:CAP] if sc > 0]
        print()
        print(f"  IN-PROMPT (made the N={CAP} cut): {in_prompt}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
