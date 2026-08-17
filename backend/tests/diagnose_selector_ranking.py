"""
Round 10b — Knowledge Selector Ranking Diagnostic (measurement only).

Round 11 extension — Scoring Sweep. Compares baseline vs two candidate
fixes for the denominator-dilution bug confirmed in Round 10b:

  (a) entity-tier addend  — +0.15 once if any transcript token appears
                            verbatim in the entry's surfaces_when phrases
  (b) sublinear denominator — replace |entry_keywords| with sqrt(|entry_keywords|)

Compared on 4 axes across the union of KEYWORD_RETRIEVAL_CASES (10) and
the Round 10b direct-definition probe (5): canonical lift, control
stability, blast radius, false-positive wins.

No production behavior change. _score_entry(explain=True) is opt-in
diagnostic scaffolding; production paths never set the flag. The
candidate scoring functions below live ONLY in this file.

Usage:
    cd backend && python tests/diagnose_selector_ranking.py          # Round 10b dump
    cd backend && python tests/diagnose_selector_ranking.py --sweep  # Round 11 sweep
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.fashion.knowledge_selector import (
    _allowed_actionability_levels,
    _allowed_coaching_surfaces,
    _derive_coaching_moment,
    _extract_keywords,
    _score_entry,
    _user_taste_directions,
    resolve_occasion,
)
from services.fashion.knowledge_store import get_entries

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
    # Resolved through the same helper `select_knowledge` uses, against the same corpus:
    # an occasion this corpus cannot match is softened to None during real selection, and
    # a diagnostic that skips that softening reports 0.0 for entries production scores
    # normally — which sends a reader chasing a filter that did not fire.
    occasion, _oov = resolve_occasion(ctx.get("occasion"), entries)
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


# ---------------------------------------------------------------------------
# Round 11 — Scoring Sweep
# ---------------------------------------------------------------------------

import math  # noqa: E402

from tests.knowledge_layer.scenarios import KEYWORD_RETRIEVAL_CASES  # noqa: E402

# Round 11 candidate scorers. Inputs are the four factors that vary across
# candidates; domain_boost / taste_boost / surface_penalty / actionability
# are kept at their per-entry values and applied uniformly outside these
# functions so the diff is isolated to the keyword-density formula.
ROUND_10B_QUERIES: list[tuple[str, str, str]] = [
    ("what is gorpcore", "gorpcore_lifecycle_2022", "broken"),
    ("what is quiet luxury", "quiet_luxury_phase_shift_and_exclusivity_mechanism", "broken"),
    ("what is japanese americana", "japanese_americana_aesthetic_framework_decode", "broken"),
    ("what is raw denim", "raw_denim_personal_patina_mechanism", "broken"),
    ("how do I keep my shirt tucked", "underwear_tuck_friction_separation_mechanism", "control"),
]


def _entity_match_for(transcript_keywords: set, entry: dict) -> bool:
    """True if any transcript keyword appears as a whole word in any of the
    entry's surfaces_when phrases. Whole-word means token-level — splits the
    phrase on whitespace/punctuation and compares set membership."""
    surfaces = entry.get("surfaces_when") or []
    if not isinstance(surfaces, list) or not transcript_keywords:
        return False
    for phrase in surfaces:
        phrase_tokens = {tok.lower().strip(".,!?'") for tok in str(phrase).replace("-", " ").split()}
        if transcript_keywords & phrase_tokens:
            return True
    return False


def score_baseline(overlap: int, kw_count: int, conf_mult: float, entity_match: bool) -> float:
    return (overlap / kw_count) * conf_mult if kw_count else 0.0


def score_a(overlap: int, kw_count: int, conf_mult: float, entity_match: bool) -> float:
    base = (overlap / kw_count) * conf_mult if kw_count else 0.0
    return base + (0.15 if entity_match else 0.0)


def score_b(overlap: int, kw_count: int, conf_mult: float, entity_match: bool) -> float:
    return (overlap / math.sqrt(kw_count)) * conf_mult if kw_count else 0.0


_CONFIDENCE_TO_MULT = {"high": 1.5, "medium": 1.0, "low": 0.5}


def _sweep_score_query(query: str, entries: list[dict], scorer) -> list[tuple[float, dict]]:
    """Score every entry with the given candidate scorer. Returns
    [(score, entry)] sorted desc. Mirrors _score_entry's filter logic
    (no_keyword_overlap, etc.) so the comparison is fair."""
    from services.fashion.knowledge_selector import _extract_keywords

    transcript_keywords = _extract_keywords(query)
    scored: list[tuple[float, dict]] = []
    for entry in entries:
        entry_keywords = entry.get("_precomputed_keywords") or set()
        if not entry_keywords or not transcript_keywords:
            scored.append((0.0, entry))
            continue
        overlap = transcript_keywords & entry_keywords
        if not overlap:
            scored.append((0.0, entry))
            continue
        conf = entry.get("confidence", "medium")
        conf_mult = _CONFIDENCE_TO_MULT.get(conf, 1.0)
        entity_match = _entity_match_for(transcript_keywords, entry)
        score = scorer(len(overlap), len(entry_keywords), conf_mult, entity_match)
        scored.append((score, entry))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def _top_n_ids(scored: list[tuple[float, dict]], n: int = 3) -> list[str]:
    return [str(e.get("rule")) for s, e in scored[:n] if s > 0]


def _rank_of(scored: list[tuple[float, dict]], rule: str) -> tuple[int, float]:
    for i, (s, e) in enumerate(scored, start=1):
        if e.get("rule") == rule:
            return i, s
    return -1, 0.0


def _all_queries() -> list[tuple[str, str | None, str]]:
    """Returns (transcript, primary_expected_rule_or_None, label) — covering
    all 10 KEYWORD_RETRIEVAL_CASES plus the 5 Round 10b queries (which
    name a single canonical). For retrieval cases, the "canonical" is
    the FIRST expected rule (the others are also acceptable; the test
    is OR-based)."""
    out: list[tuple[str, str | None, str]] = []
    for transcript, expected_rules, description in KEYWORD_RETRIEVAL_CASES:
        primary = expected_rules[0] if expected_rules else None
        out.append((transcript, primary, description))
    for transcript, canonical, label in ROUND_10B_QUERIES:
        out.append((transcript, canonical, f"round10b:{label}"))
    return out


def _judge_displacement(query: str, displaced_id: str, new_id: str) -> str:
    """Hand-judgment placeholder — the deliverable asks us to flag whether
    new_id is clearly less relevant than displaced_id. Heuristic: if new_id
    shares a slug stem with the query's first keyword, lean "better";
    otherwise just print the displacement and let Marcus judge in the
    output. This function exists so the printout is consistent, not to
    automate the call."""
    return f"{displaced_id} → {new_id}"


def sweep() -> int:
    entries = get_entries()
    queries = _all_queries()
    rule_to_entry = {e.get("rule"): e for e in entries}

    # Per-query top-3 under each scorer
    results: dict[str, dict[str, list[str]]] = {}
    canonical_ranks: dict[str, dict[str, tuple[int, float]]] = {}

    for transcript, canonical, label in queries:
        sc_baseline = _sweep_score_query(transcript, entries, score_baseline)
        sc_a = _sweep_score_query(transcript, entries, score_a)
        sc_b = _sweep_score_query(transcript, entries, score_b)
        results[transcript] = {
            "baseline": _top_n_ids(sc_baseline),
            "a": _top_n_ids(sc_a),
            "b": _top_n_ids(sc_b),
            "label": label,
            "canonical": canonical or "?",
        }
        if canonical:
            canonical_ranks[transcript] = {
                "baseline": _rank_of(sc_baseline, canonical),
                "a": _rank_of(sc_a, canonical),
                "b": _rank_of(sc_b, canonical),
            }

    # ------------------------------------------------------------------
    # Axis 1 — canonical lift for the 4 broken queries
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("AXIS 1 — CANONICAL LIFT (broken queries from Round 10b)")
    print("=" * 84)
    print(f"{'Query':<46} {'Baseline':>10} {'(a)':>10} {'(b)':>10}")
    print("-" * 84)
    broken_targets = [q for q, c, lab in queries if lab == "round10b:broken"]
    canonicals_top3 = {"baseline": 0, "a": 0, "b": 0}
    for q in broken_targets:
        ranks = canonical_ranks[q]
        rb, _ = ranks["baseline"]
        ra, _ = ranks["a"]
        rbv, _ = ranks["b"]
        print(f"{q:<46} {rb:>10} {ra:>10} {rbv:>10}")
        if 1 <= rb <= 3:
            canonicals_top3["baseline"] += 1
        if 1 <= ra <= 3:
            canonicals_top3["a"] += 1
        if 1 <= rbv <= 3:
            canonicals_top3["b"] += 1
    print(
        f"{'TOTAL in top-3':<46} {canonicals_top3['baseline']:>6}/4 {canonicals_top3['a']:>6}/4 {canonicals_top3['b']:>6}/4"
    )

    # ------------------------------------------------------------------
    # Axis 2 — control stability
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("AXIS 2 — CONTROL STABILITY (how do I keep my shirt tucked)")
    print("=" * 84)
    ctrl_query = "how do I keep my shirt tucked"
    ctrl_canonical = "underwear_tuck_friction_separation_mechanism"
    print(f"{'Scorer':<14} {'Canonical rank':>16} {'Score':>10} {'Runner-up':>12} {'Gap':>10}")
    print("-" * 84)
    for sc_name, scorer in [("baseline", score_baseline), ("a", score_a), ("b", score_b)]:
        sc = _sweep_score_query(ctrl_query, entries, scorer)
        rank, score = _rank_of(sc, ctrl_canonical)
        ru_score = sc[1][0] if len(sc) > 1 else 0.0
        gap = score - ru_score
        print(f"{sc_name:<14} {rank:>16} {score:>10.3f} {ru_score:>12.3f} {gap:>+10.3f}")

    # ------------------------------------------------------------------
    # Axis 3 — blast radius across all 15 queries
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("AXIS 3 — BLAST RADIUS (top-3 set changes vs baseline)")
    print("=" * 84)
    changes_a: list[tuple[str, list[str], list[str]]] = []
    changes_b: list[tuple[str, list[str], list[str]]] = []
    for q, _, _ in queries:
        base = results[q]["baseline"]
        a = results[q]["a"]
        b = results[q]["b"]
        if set(base) != set(a):
            changes_a.append((q, base, a))
        if set(base) != set(b):
            changes_b.append((q, base, b))

    print(f"(a) entity-tier:  {len(changes_a)} / {len(queries)} queries changed top-3")
    for q, base, new in changes_a:
        added = [r for r in new if r not in base]
        removed = [r for r in base if r not in new]
        print(f"  {q!r}")
        print(f"    baseline: {base}")
        print(f"    (a)     : {new}")
        print(f"    +added: {added}  -removed: {removed}")
    print()
    print(f"(b) sublinear:    {len(changes_b)} / {len(queries)} queries changed top-3")
    for q, base, new in changes_b:
        added = [r for r in new if r not in base]
        removed = [r for r in base if r not in new]
        print(f"  {q!r}")
        print(f"    baseline: {base}")
        print(f"    (b)     : {new}")
        print(f"    +added: {added}  -removed: {removed}")

    # ------------------------------------------------------------------
    # Axis 4 — false-positive wins (raw data; judgment in the deliverable)
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("AXIS 4 — DISPLACEMENTS (judge whether new top-1 is better/worse)")
    print("=" * 84)
    print("\n--- (a) entity-tier displacements ---")
    for q, base, new in changes_a:
        if base and new and base[0] != new[0]:
            print(f"  {q!r}: {base[0]}  →  {new[0]}")
    print("\n--- (b) sublinear displacements ---")
    for q, base, new in changes_b:
        if base and new and base[0] != new[0]:
            print(f"  {q!r}: {base[0]}  →  {new[0]}")

    # ------------------------------------------------------------------
    # Edge case — descriptive query that doesn't name the trend
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("EDGE CASE — descriptive query ('those outdoorsy techwear fits')")
    print("=" * 84)
    desc_query = "those outdoorsy techwear fits"
    for sc_name, scorer in [("baseline", score_baseline), ("a", score_a), ("b", score_b)]:
        sc = _sweep_score_query(desc_query, entries, scorer)
        top3 = _top_n_ids(sc, 3)
        gorp_rank, gorp_score = _rank_of(sc, "gorpcore_lifecycle_2022")
        print(f"  {sc_name:<10}  top3={top3}")
        print(f"            gorpcore_lifecycle_2022 rank={gorp_rank} score={gorp_score:.3f}")

    # ------------------------------------------------------------------
    # SUMMARY TABLE
    # ------------------------------------------------------------------
    print("\n" + "=" * 84)
    print("SUMMARY")
    print("=" * 84)
    print(f"{'Metric':<28} | {'Baseline':>10} | {'(a) entity-tier':>16} | {'(b) sublinear':>14}")
    print("-" * 84)
    print(
        f"{'Canonicals in top-3 (broken)':<28} | {canonicals_top3['baseline']:>5}/4    | "
        f"{canonicals_top3['a']:>5}/4         | {canonicals_top3['b']:>5}/4"
    )
    sc_b_ctrl = _sweep_score_query(ctrl_query, entries, score_baseline)
    sc_a_ctrl = _sweep_score_query(ctrl_query, entries, score_a)
    sc_bb_ctrl = _sweep_score_query(ctrl_query, entries, score_b)
    rank_base, _ = _rank_of(sc_b_ctrl, ctrl_canonical)
    rank_a, _ = _rank_of(sc_a_ctrl, ctrl_canonical)
    rank_b, _ = _rank_of(sc_bb_ctrl, ctrl_canonical)
    print(f"{'Control rank':<28} | {rank_base:>10} | {rank_a:>16} | {rank_b:>14}")
    print(
        f"{'Queries with changed top-3':<28} | {'—':>10} | "
        f"{f'{len(changes_a)}/{len(queries)}':>16} | {f'{len(changes_b)}/{len(queries)}':>14}"
    )
    return 0


if __name__ == "__main__":
    if "--sweep" in sys.argv:
        raise SystemExit(sweep())
    raise SystemExit(main())
