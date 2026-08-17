"""Selector anchoring probe — WHY do two entries clear the floor on unrelated outfits?

Board #435 §4 (Marcus-cleared) reprioritized a SELECTOR ANCHORING PASS ahead of the situation
artifact and slice 2, because two entries fire on turns they have nothing to do with — in PROD on
every coaching-selector turn, and in the reasoner's Phase-B mechanics fire:

    texture_invites_touch_as_subconscious_proximity_cue   (context, domain=fabric)
    mens_chinos_default_straight_not_slim                 (directive, domain=fit)

This is INSTRUMENT-BEFORE-TUNING (#424 §5 / the engineering principle). It changes nothing. It
replays realistic selector contexts through `_score_entry(explain=True)` and prints the full
attribution: which transcript tokens matched, each token's corpus IDF, the sqrt denominator, and
every multiplier — so the anchoring proposal is written off measured decomposition rather than a
guess about "the floor".

WHY THE FLOOR IS NOT THE STORY (board #427 §A, a correction to a dozen earlier posts): the
reasoner fires B's knowledge at KNOWLEDGE_MIN_RELEVANCE = 0.4, well above the ~0.10 noise peak.
These entries score ABOVE 0.4 on unrelated outfits. The selector's own docstring (verified against
Round-2 transcripts) says raising the floor "suppresses real hits before it removes noise" and
names the real levers: topical anchoring and keyword distinctiveness.

CONTEXT PROVENANCE (fixture disclosure, standing requirement from board #420 §3):
  * The three outfit contexts are REAL gpt-4o Phase-A perceptions, replayed verbatim from
    evals/reasoner/run1.json (`a_accuracy`) — not hand-authored garment lists.
  * They are the only saved perceptions available offline. The handoff also names 80s/kango fits
    where these two entries fired; those perceptions were not persisted, so this probe cannot
    speak to them. What it CANNOT test: whether a fix generalizes beyond these three outfits.
  * The two synthetic control transcripts at the bottom are marked as such — they exist to show
    what an ON-topic turn scores, which is the number any fix must not damage.

Usage (offline, no LLM, no DB):
    python -m scripts.reasoner_selector_probe                # attribution per context
    python -m scripts.reasoner_selector_probe --whatif       # simulate candidate anchoring rules
    python -m scripts.reasoner_selector_probe --prevalence   # corpus-wide lone-token triggers
    python -m scripts.reasoner_selector_probe --phase fit    # C scope instead of B
    python -m scripts.reasoner_selector_probe --top 12       # deeper ranked list

The reading of this probe's output, and the proposal it feeds, live in
evals/reasoner/SELECTOR_ANCHORING_PROPOSAL.md.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.fashion.knowledge_selector import (
    _CONFIDENCE_WEIGHTS,
    _allowed_actionability_levels,
    _allowed_coaching_surfaces,
    _corpus_idf,
    _derive_coaching_moment,
    _extract_keywords,
    _score_entry,
    _user_taste_directions,
    resolve_occasion,
)
from services.fashion.knowledge_store import get_entries
from services.reasoner.config import (
    B_MECHANICS_DOMAINS,
    C_TASTE_BRAND_DOMAINS,
    KNOWLEDGE_MIN_RELEVANCE,
)
from services.reasoner.pipeline import strip_occasion_tokens

# The two entries board #435 §4 named, plus the third one #426 recorded as noise in the same fire.
# Keyed on `rule` (the slug the artifact records).
SUSPECTS = (
    "texture_invites_touch_as_subconscious_proximity_cue",
    "mens_chinos_default_straight_not_slim",
    "tropical_formal_as_named_register",
)

# Role words that pipeline._b_context emits into EVERY Phase-B knowledge transcript
# (it renders each garment as f"{role} {description}"). They are constant across all B turns, so
# they carry zero topical information — yet corpus IDF rates them as distinctive, because they are
# rare among curated entry keyword sets. This list is the WHAT-IF input for candidate fix 1; the
# shipping selector does not know about it.
PIPELINE_ROLE_WORDS = frozenset({"top", "bottom", "footwear", "accessory", "outerwear", "layer"})

RUN1 = Path(__file__).resolve().parent.parent.parent / "evals" / "reasoner" / "run1.json"

# The real-photo run's actual subject (scripts/reasoner_round7_realphoto.py _UTTERANCE/_OCCASION) —
# the configuration board #426 observed the noise fires in. Kept verbatim, not paraphrased.
REALRUN_UTTERANCE = "how does this look for date night"
REALRUN_OCCASION = "date night"


def _b_transcript(garments: list[dict[str, Any]], utterance: str) -> str:
    """Reproduce pipeline._b_context's transcript shape: utterance + role/description pairs.

    The real pipeline concatenates the utterance, the A-perceived garments, and the intake
    garments. Offline we have the perception only, which is the dominant term."""
    seen = " ".join(f"{g.get('role', '')} {g.get('description', '')}".strip() for g in garments)
    return " ".join(p for p in (utterance, seen) if p)


def _load_contexts() -> list[tuple[str, str, dict[str, Any]]]:
    """(label, provenance, context) triples. Context matches the pipeline's knowledge-context dict.

    Each photo is replayed TWICE, which is the controlled comparison that separates the two
    failure modes:
      * `realrun`  — the real-photo run's actual subject (scripts/reasoner_round7_realphoto.py
                     _UTTERANCE / _OCCASION). This is the configuration in which board #426
                     observed the noise fires.
      * `neutral`  — the same perception with an utterance carrying no occasion words.
      * `step1`    — the SHIPPED anchoring Step 1 (board #444 §2): the same realrun subject with
                     `pipeline.strip_occasion_tokens` applied and the structured occasion KEPT.
                     Not a replica — it calls the shipping helper, so this arm measures the code.
    An entry that fires in both `realrun` and `neutral` is pulled in by the GARMENTS; one that fires
    only in `realrun` is pulled in by the UTTERANCE. `step1` is what actually ships: unlike
    `neutral` it still carries the occasion as the structured hard gate, so it separates "removed a
    duplicate" from "dropped the occasion signal".
    """
    out: list[tuple[str, str, dict[str, Any]]] = []
    if RUN1.exists():
        run1 = json.loads(RUN1.read_text(encoding="utf-8"))
        for photo, garments in (run1.get("a_accuracy") or {}).items():
            label = Path(photo).name
            out.append(
                (
                    f"{label} [realrun]",
                    "REAL gpt-4o Phase-A perception (run1.json) + the real-photo run's actual "
                    f"utterance {REALRUN_UTTERANCE!r} / occasion {REALRUN_OCCASION!r}",
                    {
                        "transcript": _b_transcript(garments, REALRUN_UTTERANCE),
                        "occasion": REALRUN_OCCASION,
                    },
                )
            )
            out.append(
                (
                    f"{label} [neutral]",
                    "same REAL perception, occasion-free utterance — isolates garment-driven firing",
                    {"transcript": _b_transcript(garments, "how does this look"), "occasion": None},
                )
            )
            out.append(
                (
                    f"{label} [step1]",
                    "same REAL subject through the SHIPPED strip_occasion_tokens — occasion words out "
                    "of the keyword transcript, structured occasion KEPT as the hard gate",
                    {
                        "transcript": _b_transcript(
                            garments, strip_occasion_tokens(REALRUN_UTTERANCE, REALRUN_OCCASION)
                        ),
                        "occasion": REALRUN_OCCASION,
                    },
                )
            )
    # Controls: what an ON-topic turn looks like. Any anchoring fix must keep these high.
    out.append(
        (
            "control:on-topic-chinos",
            "SYNTHETIC control — the turn this entry is FOR",
            {"transcript": "what fit should my chinos be, these slim chinos feel dated", "occasion": None},
        )
    )
    out.append(
        (
            "control:on-topic-texture",
            "SYNTHETIC control — the turn this entry is FOR",
            {"transcript": "what fabric should I wear on a first date, thinking merino or flannel", "occasion": None},
        )
    )
    return out


def _score_all(entries: list[dict[str, Any]], ctx: dict[str, Any]) -> list[tuple[float, dict, dict]]:
    """Score every candidate, returning (score, entry, breakdown) sorted desc."""
    coaching_moment = ctx.get("coaching_moment") or _derive_coaching_moment(ctx)
    _n, idf_map = _corpus_idf(entries)
    # Same helper `select_knowledge` uses, against the same candidate list — an occasion
    # the corpus cannot match is softened to None in real selection, and a probe that
    # skips that reports 0.0 for entries production scores normally.
    occasion, _oov = resolve_occasion(ctx.get("occasion"), entries)
    rows: list[tuple[float, dict, dict]] = []
    for e in entries:
        score, bd = _score_entry(
            entry=e,
            transcript_keywords=_extract_keywords(ctx.get("transcript", "")),
            allowed_act=_allowed_actionability_levels(coaching_moment),
            allowed_surfaces=_allowed_coaching_surfaces(ctx.get("current_state")),
            coaching_moment=coaching_moment,
            occasion=occasion,
            user_taste_directions=_user_taste_directions(ctx.get("taste_identity")),
            current_state=ctx.get("current_state"),
            idf_map=idf_map,
            explain=True,
        )
        rows.append((float(score), e, bd))
    rows.sort(key=lambda r: r[0], reverse=True)
    return rows


def _attribute(entry: dict[str, Any], bd: dict[str, Any], idf_map: dict[str, float]) -> str:
    """Per-token attribution of the keyword_score: which tokens carried it, and how much."""
    overlap = sorted(bd.get("keyword_overlap") or set())
    total_kw = bd.get("entry_keywords_total") or 0
    denom = math.sqrt(total_kw) if total_kw else 0.0
    lines = [f"      matched {len(overlap)}/{total_kw} entry keywords; denom=sqrt({total_kw})={denom:.2f}"]
    for tok in sorted(overlap, key=lambda t: -idf_map.get(t, 0.0)):
        idf = idf_map.get(tok, 0.0)
        lines.append(f"        {tok:<18} idf={idf:6.3f}  contributes {idf / denom if denom else 0:.4f}")
    lines.append(
        f"      keyword_score={bd['keyword_score']:.4f}"
        f"  x domain({bd['domain']})={bd['domain_boost']}"
        f"  x confidence({bd['confidence']})={bd['confidence_weight']}"
        f"  x taste={bd['taste_boost']}"
        f"  x actionability({bd['actionability_level']})={bd['actionability_bias']}"
        f"  x surface={bd['surface_penalty']}"
        f"  = {bd['final']:.4f}"
    )
    return "\n".join(lines)


def _lone_token_triggers(entry: dict[str, Any], idf_map: dict[str, float], floor: float) -> list[tuple[str, float]]:
    """Which SINGLE keyword, alone in a transcript, already clears the floor for this entry?

    This is the anchoring question stated precisely. An entry that fires on one generic token has
    no topical anchor: the token is doing all the work, and any turn containing it — whatever it is
    about — pulls the entry in. Multipliers are applied at their turn-independent values (domain
    boost is 1.0 for coaching_moment='general', which is what both the B fire and an ordinary
    coaching turn derive), so this is the floor of what the entry can score, not the ceiling.
    """
    kws: set[str] = entry.get("_precomputed_keywords") or set()
    if not kws:
        return []
    denom = math.sqrt(len(kws))
    mult = _CONFIDENCE_WEIGHTS.get(entry.get("confidence", "medium"), 1.0)
    out = [(kw, (idf_map.get(kw, 0.0) / denom) * mult) for kw in kws]
    return sorted([(kw, s) for kw, s in out if s >= floor], key=lambda t: -t[1])


def _best_phrase(entry: dict[str, Any], transcript_kw: set[str]) -> tuple[float, str]:
    """Best-covered authored `surfaces_when` phrase: (coverage, phrase).

    The authors wrote surfaces_when as QUERY-SHAPED PHRASES ("what fabric to wear on a date",
    "men's bottom weight styling"). `_precompute_keywords` unions them into one bag of unigrams,
    which discards the conjunction: an entry that means "date AND fabric" fires on "date" alone.
    Coverage measures the conjunction the author actually wrote.
    """
    phrases = entry.get("surfaces_when")
    if not isinstance(phrases, list) or not phrases:
        return 0.0, "(no surfaces_when)"
    best = (0.0, "")
    for p in phrases:
        if not isinstance(p, str):
            continue
        toks = _extract_keywords(p)
        if not toks:
            continue
        cov = len(toks & transcript_kw) / len(toks)
        if cov > best[0]:
            best = (cov, p)
    return best if best[1] else (0.0, "(no tokenizable phrase)")


def _max_phrase_coverage(entry: dict[str, Any], transcript_kw: set[str]) -> float:
    return _best_phrase(entry, transcript_kw)[0]


def _whatif(
    candidates: list[dict[str, Any]],
    contexts: list[tuple[str, str, dict[str, Any]]],
    floor: float,
    max_entries: int = 3,
) -> None:
    """Simulate two candidate anchoring rules. SIMULATION ONLY — the selector is not modified.

    The reasoner takes the top `max_entries` (3) above the floor, so what matters is not just
    "does the noise entry clear" but "what does it displace".

    RULE 1 — strip pipeline role words from the B transcript. Reasoner-side, prod-untouched.
    RULE 2 — require >= 2 matched keywords for an entry to clear. Prod-side (Marcus's lane).
    RULE 1+2 — both.
    """
    print("\n" + "=" * 100)
    print("WHAT-IF (SIMULATION ONLY — nothing in the selector is changed by this script)")
    print(f"  RULE 1: drop pipeline role words {sorted(PIPELINE_ROLE_WORDS)} from the B transcript")
    print("  RULE 2: an entry needs >= 2 matched keywords to clear the floor")
    print(f"  Reported as the top {max_entries} the reasoner would actually fire.")
    print("=" * 100)

    def top_n(
        ctx: dict[str, Any], strip_roles: bool, min_matches: int, min_phrase_cov: float
    ) -> list[tuple[str, float, int]]:
        c = dict(ctx)
        if strip_roles:
            toks = [t for t in str(ctx.get("transcript", "")).split() if t.lower() not in PIPELINE_ROLE_WORDS]
            c["transcript"] = " ".join(toks)
        t_kw = _extract_keywords(str(c.get("transcript", "")))
        rows = _score_all(candidates, c)
        out = []
        for score, e, bd in rows:
            n_match = len(bd.get("keyword_overlap") or set())
            if score >= floor and n_match >= min_matches and _max_phrase_coverage(e, t_kw) >= min_phrase_cov:
                out.append((str(e.get("rule", "?")), score, n_match))
            if len(out) >= max_entries:
                break
        return out

    for label, _prov, ctx in contexts:
        print(f"\n  {label}")
        for name, strip_roles, min_matches, min_cov in (
            ("baseline      ", False, 1, 0.0),
            ("rule 1        ", True, 1, 0.0),
            ("rule 2        ", False, 2, 0.0),
            ("rule 3 (>=.50)", False, 1, 0.50),
            ("rule 3 (>=.67)", False, 1, 0.67),
            ("rule 3 (=1.00)", False, 1, 1.00),
        ):
            fired = top_n(ctx, strip_roles, min_matches, min_cov)
            rendered = ", ".join(f"{r}({s:.2f}/{n}kw)" for r, s, n in fired) or "(nothing fires)"
            print(f"      {name} {rendered}")

    print("\n  MAX PHRASE COVERAGE per suspect per context (the rule-3 statistic):")
    for label, _prov, ctx in contexts:
        t_kw = _extract_keywords(str(ctx.get("transcript", "")))
        cells = []
        for suspect in SUSPECTS:
            e = next((x for x in candidates if x.get("rule") == suspect), None)
            if e is None:
                continue
            cov, phrase = _best_phrase(e, t_kw)
            cells.append(f"{suspect.split('_')[0]}={cov:.2f}({phrase})")
        print(f"      {label:<26} " + "  ".join(cells))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phase", choices=("verdict", "fit"), default="verdict", help="B (verdict) or C (fit) scope")
    ap.add_argument("--top", type=int, default=8, help="how many ranked entries to print per context")
    ap.add_argument("--floor", type=float, default=KNOWLEDGE_MIN_RELEVANCE)
    ap.add_argument(
        "--whatif",
        action="store_true",
        help="simulate candidate anchoring rules (changes nothing; feeds the proposal)",
    )
    ap.add_argument(
        "--prevalence",
        action="store_true",
        help="corpus-wide: how many entries have a lone-token trigger (is this 2 entries or systemic?)",
    )
    args = ap.parse_args()

    domains = B_MECHANICS_DOMAINS if args.phase == "verdict" else C_TASTE_BRAND_DOMAINS
    candidates = [e for e in get_entries() if e.get("domain") in domains]
    _n, idf_map = _corpus_idf(candidates)

    print("=" * 100)
    print(f"SELECTOR ANCHORING PROBE — phase={args.phase} floor={args.floor} candidates={len(candidates)}")
    print("Instrument only. Nothing is tuned here. Board #435 §4.")
    print("=" * 100)

    fire_counts: dict[str, int] = {s: 0 for s in SUSPECTS}
    contexts = _load_contexts()
    for label, provenance, ctx in contexts:
        rows = _score_all(candidates, ctx)
        print(f"\n\n### {label}")
        print(f"    provenance: {provenance}")
        print(f"    transcript: {ctx['transcript'][:160]}")
        print(f"\n    RANKED (top {args.top}, floor={args.floor}):")
        for score, e, _bd in rows[: args.top]:
            mark = "FIRES" if score >= args.floor else "     "
            print(f"      {mark} {score:7.4f}  {e.get('rule', '?')[:66]:<66} [{e.get('domain')}]")

        for suspect in SUSPECTS:
            hit = next((r for r in rows if r[1].get("rule") == suspect), None)
            if hit is None:
                print(f"\n    {suspect}: NOT IN SCOPE for this phase")
                continue
            score, entry, bd = hit
            rank = rows.index(hit) + 1
            fired = score >= args.floor
            if fired:
                fire_counts[suspect] += 1
            print(f"\n    SUSPECT {suspect}")
            print(f"      score={score:.4f} rank={rank}/{len(rows)} fires={fired} (floor {args.floor})")
            if bd.get("filtered"):
                print(f"      FILTERED: {bd['filtered']}")
            else:
                print(_attribute(entry, bd, idf_map))

    print("\n\n" + "=" * 100)
    print("FIRE RATE ACROSS CONTEXTS (2 of these contexts are the entries' OWN on-topic controls)")
    for suspect, count in fire_counts.items():
        print(f"  {suspect}: {count}/{len(contexts)}")

    print("\n" + "=" * 100)
    print(f"LONE-TOKEN TRIGGERS — which single word alone clears the floor ({args.floor})?")
    print("=" * 100)
    for suspect in SUSPECTS:
        entry = next((e for e in candidates if e.get("rule") == suspect), None)
        if entry is None:
            print(f"\n  {suspect}: not in this phase's scope")
            continue
        trig = _lone_token_triggers(entry, idf_map, args.floor)
        kws = entry.get("_precomputed_keywords") or set()
        print(f"\n  {suspect}  ({len(trig)}/{len(kws)} keywords fire it ALONE)")
        for kw, s in trig:
            print(f"      {kw:<16} -> {s:.4f}")

    if args.whatif:
        _whatif(candidates, contexts, args.floor)

    if args.prevalence:
        print("\n" + "=" * 100)
        print("PREVALENCE — is the lone-token trigger a 2-entry defect or a corpus-wide property?")
        print("=" * 100)
        rows = []
        for e in candidates:
            kws = e.get("_precomputed_keywords") or set()
            if not kws:
                continue
            trig = _lone_token_triggers(e, idf_map, args.floor)
            rows.append((len(trig) / len(kws), len(trig), len(kws), str(e.get("rule", "?"))))
        rows.sort(reverse=True)
        any_trigger = [r for r in rows if r[1] > 0]
        print(f"  entries with >=1 lone-token trigger: {len(any_trigger)}/{len(rows)}")
        print(f"  median share of keywords that fire alone: {sorted(r[0] for r in rows)[len(rows) // 2]:.2f}")
        print("\n  WORST 15 by share of keywords that fire alone:")
        for share, n_trig, n_kw, rule in rows[:15]:
            print(f"      {share:5.2f}  {n_trig:3d}/{n_kw:<3d}  {rule[:70]}")
    print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
