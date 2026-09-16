"""
Knowledge selector — pick relevant entries for a coaching turn.

Pure selection logic, no async. The hot path on every coaching turn; must
complete in <10ms on the ~220-entry corpus.

Telemetry exception (2026-05-26): `select_knowledge` emits one `[PIPELINE]`
log per call and, when the caller threads a `context["_pipeline_metrics"]`
dict, writes the selected-entry count/domains into it. This is the only way
to surface the count for the per-turn summary line without editing
`prompts/eura_coaching_system.build_coaching_prompt` (the read-only caller) or
changing this function's return signature (same read-only call site). It does
NOT affect selection results and is guarded so it never raises.

Per Phase 2 plan §3.4. Reads `entry["_precomputed_keywords"]` populated at
load time by `knowledge_store._precompute_keywords` — never tokenizes per
call.
"""

from __future__ import annotations

import logging
import math
import os
import re
import time
from typing import Any

from prompts.fashion_reasoning import estimate_rendered_tokens
from services.fashion.knowledge_store import (
    _STOPWORDS,
    _tokenize,
    get_entries,
)
from services.observability import turn_record

logger = logging.getLogger(__name__)

# Step 4b context anchor gate. Directive entries are anchored by their occasion/
# actionability conditions and the min_relevance floor; context entries (brand/trend/
# cultural) have no such anchor and otherwise qualify on loose keyword overlap —
# the structural cause of the bleed measured in 4a (carhartt/trend/cultural
# entries firing on color and outfit-check turns). A context entry must instead
# clear this coverage_score floor, a bar ABOVE the directive min_relevance, so it
# earns its place with distinctive overlap rather than vibe overlap.
#
# Calibrated against the live 274-entry corpus (measured, not guessed): context
# bleed on color/outfit turns scores coverage ~0.5-1.07 (a single incidental
# token against a rich entry → modest normalized coverage), while genuinely
# on-topic context scores higher — kapital 2.0 / basics 1.72 on a budget turn,
# asap entries 1.5-1.97 on a celebrity turn, gorpcore 1.17 / raw-denim 2.28 /
# japanese-americana 1.38 on direct "what is X" turns. 1.1 sits in the gap: it
# cuts the bleed (norwegian/olive ~1.07) and keeps the on-topic signal. Known
# casualty: a keyword-rich context entry for a popular brand on a terse query
# (carhartt_wip, cov 0.86 — its brand token's IDF diluted across many corpus
# entries) falls below the floor; that take is supplied by the brand_graph block
# on known-brand queries instead. Deliberately a named, easily-tuned constant —
# the cut/keep window is narrow on this corpus.
_CONTEXT_COVERAGE_FLOOR: float = 0.30
# 2026-08-17 — RE-MEASURED, not re-tuned. `coverage_score` moved from an unbounded
# entry-length-normalized quantity to a 0-1 fraction of the query's distinctive mass
# (see the block in `_score_entry`), so every number in the paragraph above is on a
# scale that no longer exists and the old 1.1 would be a total gate bypass.
#
# Measured on the new scale across the 12 labeled retrieval cases plus 8 bleed turns:
#   floor 0.30 / 0.35 -> 11/12 cases, 17/28 expected entries, 3 bleed context entries
#   floor 0.40        -> 11/12 cases, 16/28,                  2 bleed
#   floor 0.55+       ->  9/12 cases, 12/28,                  0 bleed
# 0.30 rather than 0.35 because a single-token match on a four-token query lands at
# exactly 0.350 — the workwear class sits ON the 0.35 boundary, and a floor should not
# be one rounding step from cutting the case it was set to admit.
#
# Honest note on the trade: simply lowering the OLD floor to 0.8 reaches the same
# 17/28 with less bleed (1 rather than 3), so on aggregate counts alone it looks
# competitive. It is not, and the aggregate hides why: at 0.8 all four workwear
# entries are STILL cut (0.422-0.667), because the old denominator makes the floor a
# cap on annotation length no matter where it is set. The two settings recover
# different entries, and only this one recovers the thoroughly-annotated class that
# the corpus work is blocked on. The extra bleed is two entries matching on a single
# common token ("fit", "chest") — a surfaces_when precision problem on those specific
# entries, addressable on its own, and not a reason to keep a gate that penalizes
# thorough annotation.


def select_knowledge(
    context: dict[str, Any],
    entries: list[dict[str, Any]] | None = None,
    # 2026-05-27 Fix 19a: default lowered 5 → 3 to combat knowledge-heavy
    # verbosity (see docstring). Pairs with Fix 19b's max_tokens=250
    # ceiling in persona_client.py — together they're the structural
    # density limit after prompt-only rules failed three rounds.
    # Tests that exercise retrieval breadth should pass an explicit
    # max_entries — see tests/knowledge_layer/test_selector.py.
    max_entries: int = 3,
    # 2026-05-29 Round 11: bumped 800 → 2500 to accommodate the new
    # format_for_voice rendering. Old format was a single line per entry
    # (~30-50 tokens); new format renders rule + guidance + conditions +
    # exceptions + anti_chatgpt and is 270-530 tokens per entry. At
    # max_entries=3 the worst case is ~1600 tokens; 2500 gives headroom.
    # Token cost is amortized by Anthropic prompt caching on the knowledge
    # prefix — the budget is a defensive cap, not a primary cost lever.
    max_tokens: int = 2500,
    # 2026-06 Step 4b: retuned 0.08 → 0.4 for the IDF score scale (Commit 1).
    # IDF roughly 5x'd live scores (firing band moved ~0.25-0.87 → ~1.2-4.0), so
    # the old 0.08 sat far below even incidental matches. 0.4 is the same
    # "just-below-the-incidental-tail" floor expressed on the new scale; it trims
    # the long tail of single-common-token matches. Precision on context-type
    # bleed is handled by the separate _CONTEXT_COVERAGE_FLOOR gate, not by
    # raising this (raising it far enough to cut color-turn noise would also
    # over-suppress legitimately-boosted directives — see STALE-BANDS note).
    min_relevance: float = 0.4,
    # Step 4b context anchor gate. Context-type entries must clear this
    # coverage_score floor (above the directive min_relevance) or they're dropped —
    # the targeted fix for brand/trend/cultural bleed on color/outfit turns.
    # Calibrated to the production 274-entry corpus (see _CONTEXT_COVERAGE_FLOOR);
    # tests on small synthetic corpora pass 0.0 to disable the N-calibrated gate.
    context_min_coverage: float = _CONTEXT_COVERAGE_FLOOR,
) -> list[dict[str, Any]]:
    """Select coaching-relevant entries from the knowledge corpus.

    Reads from `context`:
      transcript, current_state, taste_identity, occasion, intent,
      modality, coaching_moment (optional; derived from the others if absent),
      camera_active (optional; defaults False).

    Returns entries sorted by descending relevance, capped at max_entries
    and approximate max_tokens. Empty list when no entry crosses `min_relevance` —
    caller drops the section and Eura falls back to her general fashion
    knowledge.

    2026-05-27: Fix 19a — max_entries default dropped 5 → 3. Three rounds
    of prompt-only density rules ("3 sentences max", few-shot examples)
    failed to keep knowledge-heavy turns under 4 sentences; Haiku used
    every entry it was given. Reducing the context structurally is more
    effective than instructing against length. Entries are still sorted
    descending so the top-3 most relevant survive — the cut removes the
    weakest matches.

    `min_relevance`: floor that drops zero / near-zero matches.

    STALE-BANDS WARNING (corrected 2026-06): earlier docs here claimed noise
    peaks ~0.10 and legit tops 0.13-0.29, with 0.08 "just below the noise band."
    That is no longer true — it predates Round 12's switch to a sqrt(len(keywords))
    keyword denominator (see the keyword-score block in `_score_entry`), which
    roughly doubled live scores. Measured against the current corpus, FIRING
    entries score ~0.25-0.87, and topical noise (e.g. a celebrity-decode entry on
    a budget turn) frequently scores ABOVE a genuinely-relevant entry on its own
    turn. So `min_relevance` does NOT cleanly separate noise from signal: raising it
    suppresses real hits before it removes noise (verified empirically against the
    Round-2 transcripts). Keep it only as a floor on incidental matches. The real
    precision levers are topical anchoring (entity / occasion / domain-to-intent
    match) and keyword distinctiveness — not this scalar. Default 0.4; 0.0 disables.

    STEP 4b (2026-06): IDF keyword weighting (Commit 1) rescaled scores ~5x, so
    min_relevance moved 0.08 → 0.4. Context-type entries get an ADDITIONAL, higher bar
    — `_CONTEXT_COVERAGE_FLOOR` on their coverage_score — because they carry no
    occasion/actionability anchor and otherwise qualify on loose "vibe" overlap.
    Directive entries are gated by min_relevance alone; context entries by both. This
    split is the targeted precision fix for the 4a brand/trend/cultural bleed.

    Never raises. The caller (`build_coaching_prompt`) wraps this in try/except
    anyway, but the function itself is defensive.
    """
    _t0 = time.monotonic()  # 2026-05-26: [PIPELINE] Stage 4 timing
    if entries is None:
        entries = get_entries()
    if not entries:
        return []

    # 2026-05-28 (Fix B Part 1): skip selection entirely on non-fashion intents.
    # Conversational turns (small_talk, general_chat, unclear, weather_check) don't
    # need fashion knowledge; the keyword matcher otherwise injects incidental
    # entries as noise. Reads a dedicated `_primary_intent` key (not `intent`) so
    # this gate doesn't alter `_derive_coaching_moment`. Gate only when the caller
    # threaded it (None = legacy caller / test → keep prior behavior).
    #
    # `knowledge_intent` OVERRIDES `_primary_intent` HERE AND NOWHERE ELSE. A shop turn can arrive
    # classified `general_chat` entirely legitimately — the bare-confirm intercept in
    # intent_classifier routes "Yes find me some" that way on purpose, so the reply reaches the
    # general-chat handler and the social-mode machinery stays armed. But `general_chat` is not in
    # `_KNOWLEDGE_INTENTS`, so prod 2026-09-01 narrated five products with the fashion layer
    # switched off (`skipped=non_fashion_intent`) on a turn that was unmistakably about clothes.
    #
    # The fix is a SECOND key rather than a rewritten `_primary_intent`, because that field has at
    # least four other consumers — the `not_an_outfit_turn` prompt section and the
    # `_READ_DELIVERY_INTENTS` gate (prompts/eura_coaching_system.py), `detect_density_overage`
    # (mira_controller.py) and the prompt-assembly telemetry (eura_persona.py). Overwriting it to
    # make this one gate pass would render commerce-shaped sections and change density mode on a
    # turn the classifier deliberately kept social.
    primary_intent = context.get("knowledge_intent") or context.get("_primary_intent")
    if primary_intent is not None and primary_intent not in _KNOWLEDGE_INTENTS:
        logger.info(
            f"[PIPELINE] stage=knowledge_select | entries=0 | domains=[] | rules=[] | "
            f"skipped=non_fashion_intent | intent={primary_intent} | latency_ms=0"
        )
        return []

    coaching_moment = context.get("coaching_moment") or _derive_coaching_moment(context)
    allowed_act = _allowed_actionability_levels(coaching_moment)
    allowed_surfaces = _allowed_coaching_surfaces(context.get("current_state"))
    transcript_keywords = _extract_keywords(context.get("transcript", ""))
    # Round 2 (P9, 2.7) — A SHOP REQUEST'S SCAFFOLDING IS NOT A TOPIC. Prod 2026-09-10, "can you
    # find me some uniqlo shirts": the three picks matched on ONE token each — `can` (dry-clean
    # rule, "can be ignored"), `find` (aesthetic-direction rule), `shirts` (the antiperspirant
    # rule, sweat stains). On a shopping turn the request verbs carry no fashion meaning, and
    # grooming/scent rules need grooming words to be relevant, not a garment noun alone.
    #
    # KEYED ON THE INTENT AS WELL AS THE MOMENT: `shop_for_item` derives the `general` moment (on
    # purpose — `shopping` strips education/planning), so a moment-only check never saw it.
    _turn_intent = context.get("knowledge_intent") or context.get("_primary_intent") or context.get("intent")
    _shop_turn = coaching_moment == "shopping" or _turn_intent in _LIVE_SHOP_INTENTS
    if _shop_turn:
        transcript_keywords = transcript_keywords - _SHOP_SCAFFOLD_TOKENS

    # Occasion soft-fallback (2026-08-13). `fsm.occasion` is a freeform classifier
    # extraction — intent_classifier's param spec is `occasion: Event type (date, work,
    # casual, formal, party)`, five examples with no enum and no normalization on the way
    # here — while the entry side is a fixed 38-token vocabulary. Matched against each
    # other by exact string, the hard gate in `_score_entry` could only ever SUBTRACT:
    # measured on the live corpus, a turn with NO occasion sees 142 of 144 occasion-
    # conditioned directives, a turn WITH one sees at most 103, and for 14 of 25 plausible
    # classifier outputs (brunch, dinner, gym, party, "night out", ...) it sees ZERO —
    # successfully extracting what the user is dressing for made the corpus empty.
    # So: an occasion the corpus has no vocabulary for degrades to the no-occasion path
    # rather than to nothing. It degrades to None *fully*, which means the Defect #6
    # event-gate below still applies — an unrecognized occasion is a cold turn, and
    # meeting_parents still cannot leak onto it. One definition of "no occasion", not two.
    _raw_occasion = _normalize_occasion(context.get("occasion"))
    occasion, occasion_out_of_vocab = resolve_occasion(context.get("occasion"), entries)
    taste_directions = _user_taste_directions(context.get("taste_identity"))

    # IDF weights over the corpus (memoized — computed once, not per turn).
    _n_entries, idf_map = _corpus_idf(entries)

    current_state = context.get("current_state")
    # S1 — computed ONCE per turn, not per entry. Empty when the flag is off or no read
    # arrived, and an empty set makes `_score_entry` arithmetically identical to today.
    vision_terms = _vision_terms(context) if _s1_enabled() else set()
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in entries:
        score = _score_entry(
            entry=entry,
            transcript_keywords=transcript_keywords,
            allowed_act=allowed_act,
            allowed_surfaces=allowed_surfaces,
            coaching_moment=coaching_moment,
            occasion=occasion,
            user_taste_directions=taste_directions,
            current_state=current_state,
            idf_map=idf_map,
            vision_terms=vision_terms,
        )
        if (
            score > min_relevance
            and _context_anchor_ok(entry, context_min_coverage)
            and not _off_topic_on_a_shop_turn(entry, _shop_turn, transcript_keywords)
        ):
            scored.append((score, entry))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    selected: list[dict[str, Any]] = []
    modality = context.get("modality", "voice")
    cumulative_tokens = 0
    for _score, entry in scored:
        if len(selected) >= max_entries:
            break
        cost = _estimate_tokens(entry, modality)
        if cumulative_tokens + cost > max_tokens and selected:
            break  # always include at least the top entry
        selected.append(entry)
        cumulative_tokens += cost

    # 2026-05-26: [PIPELINE] Stage 4 — knowledge selection. Log entry IDs/domains
    # (not full content) + latency. Write count/domains into the per-turn metrics
    # dict (if the controller threaded one through context) so the summary line
    # can report knowledge_entries without re-running selection. No session/user
    # in scope here — correlate via the summary line.
    try:
        _domains = sorted({str(e.get("domain")) for e in selected if e.get("domain")})
        _rules = [str(e.get("rule", "?")) for e in selected]
        # `occasion_oov` names the soft-fallback when it fires: the turn carried an
        # occasion the corpus has no vocabulary for, so it was treated as a cold turn.
        # A run of these in the logs is the signal that the classifier and the corpus
        # have drifted apart — which is the failure this fallback makes survivable
        # rather than silent, not one it fixes.
        _oov = f" | occasion_oov={_raw_occasion!r}" if occasion_out_of_vocab else ""
        # S1 — SAY WHETHER THE WIRE CARRIED ANYTHING. `vision_terms=0` on a photo turn is the
        # difference between "the read had nothing to say" and "the flag is off", and without
        # it in the line the only way to tell them apart is to reproduce the turn.
        _vis = f" | vision_terms={len(vision_terms)}" if _s1_enabled() else ""
        logger.info(
            f"[PIPELINE] stage=knowledge_select | entries={len(selected)} | "
            f"domains={_domains} | rules={_rules}{_oov}{_vis} | "
            f"latency_ms={(time.monotonic() - _t0) * 1000:.0f}"
        )
        _metrics = context.get("_pipeline_metrics") if isinstance(context, dict) else None
        if isinstance(_metrics, dict):
            _metrics["knowledge_entries"] = len(selected)
            _metrics["knowledge_domains"] = _domains
            _metrics["knowledge_entry_ids"] = _rules
        # Per-turn record (board #127), draft field. The `rule` slug is an entry's
        # identity in entries.jsonl — there is no separate id column — so it is what
        # a reader needs in order to go and look at what she was actually handed.
        # Unlike the count above, this outlives the log line: "she gave generic
        # advice" and "the entry that would have made it specific was never
        # selected" are different bugs, and only the id list separates them.
        turn_record.note(knowledge_selected=_rules, knowledge_domains=_domains)
        if occasion_out_of_vocab:
            turn_record.note(knowledge_occasion_oov=_raw_occasion)
    except Exception:
        pass  # instrumentation must never break the hot path

    return selected


# ---------------------------------------------------------------------------
# coaching_moment derivation
# ---------------------------------------------------------------------------

# Shopping-keyword indicators on the transcript itself.
#
# Matched as TOKENS, not substrings. As substrings these fired on any word that merely
# contained one of them — measured against real phrasings, "look like a COSTume", "these
# boots are WORTHless" and "a BRANDy colored knit" all resolved the turn to `shopping`,
# which strips `education` and `planning` out of the allowed actionability levels. A
# misread of the turn's purpose is expensive here precisely because the moment gates what
# she is allowed to reach for.
#
# What this does NOT fix: a keyword used in a non-shopping sense is still a real token
# ("I ORDERED my thoughts", "raw denim WORTH it"). No amount of tokenizing catches those —
# the rule ordering below does, by letting a classified intent outrank the keyword guess.
# This list is a fallback for when the classifier gave us nothing to go on, and it is only
# safe in that role.
#
# `_tokenize` does not stem, so inflections are listed explicitly — otherwise tokenizing
# would just trade the false positives above for false negatives on "buying", "brands",
# "costs". Listing them beats stemming: the set is small, and a stemmer would reintroduce
# exactly the fuzzy matching this is removing.
_SHOPPING_KEYWORDS: frozenset[str] = frozenset(
    {
        "buy",
        "buying",
        "buys",
        "bought",
        "worth",
        "price",
        "prices",
        "priced",
        "pricing",
        "brand",
        "brands",
        "dollar",
        "dollars",
        "afford",
        "affordable",
        "purchase",
        "purchases",
        "purchasing",
        "order",
        "orders",
        "ordering",
        "ordered",
        "cost",
        "costs",
        "expensive",
    }
)

# Intent name string constants (mirror controller/intent_classifier.py taxonomy).
_OUTFIT_CHECK_INTENTS: frozenset[str] = frozenset({"analyze_outfit", "rate_outfit"})
_SHOPPING_INTENTS: frozenset[str] = frozenset({"find_complementary", "check_compatibility"})
# `shop_for_item` is a LIVE product search, and it was the one shopping turn this set did not
# name. Prod 2026-08-31, every single shop turn: `knowledge_select ... skipped=non_fashion_intent`.
# Eura picked between a J. Press oxford and an UNTUCKit with the fashion knowledge layer — the
# thing CLAUDE.md calls the product's center of gravity — switched off, which is exactly the turn
# it exists for. Selection is a ~274-entry in-memory scan (no LLM, no network, latency_ms=2), so
# the gate was never buying cost; it buys precision, and precision is not what a shop turn needs
# less of than a styling question.
_LIVE_SHOP_INTENTS: frozenset[str] = frozenset({"shop_for_item"})
_STYLE_EXPLORATION_INTENTS: frozenset[str] = frozenset(
    {
        "fashion_question",
        "create_outfit",
        "celebrity_style",
        "accessory_question",
        "scent_question",
        "grooming_question",
        "venue_dress_code",
    }
)

# 2026-05-28: intents that warrant fashion-knowledge injection. Anything NOT in
# here (small_talk, general_chat, unclear, weather_check) skips selection — those
# are conversational turns that don't reason over curated styling entries, and the
# keyword matcher otherwise injects incidental matches as noise. Built from the
# existing fashion-intent sets plus the coaching/improvement intents.
#: Round 2 (2.7) — request scaffolding on a shopping turn: verbs and fillers that say HOW he is
#: asking, never WHAT about. Removed from the transcript keywords only when the moment is
#: shopping, so "how do I find my style" keeps its `find`.
_SHOP_SCAFFOLD_TOKENS: frozenset[str] = frozenset(
    {
        "can",
        "could",
        "would",
        "will",
        "find",
        "get",
        "show",
        "help",
        "want",
        "need",
        "some",
        "any",
        "please",
        "looking",
        "pull",
        "grab",
        "buy",
        "shop",
        "search",
        "me",
        "you",
        "i",
        "a",
        "an",
        "the",
        "for",
    }
)
#: Domains whose rules need their own vocabulary in the turn to be relevant to a shop request —
#: a garment noun alone ("shirts") is not a grooming question.
_SHOP_OFF_TOPIC_DOMAINS: frozenset[str] = frozenset({"grooming", "scent"})
_GROOMING_CUES: frozenset[str] = frozenset(
    {
        "sweat",
        "sweating",
        "odor",
        "odour",
        "deodorant",
        "antiperspirant",
        "stain",
        "stains",
        "smell",
        "scent",
        "fragrance",
        "cologne",
        "perfume",
        "hair",
        "beard",
        "skin",
        "shave",
        "grooming",
        "haircut",
    }
)


def _off_topic_on_a_shop_turn(entry: dict[str, Any], shop_turn: bool, transcript_keywords: set[str]) -> bool:
    """True for a grooming/scent rule on a shopping turn that carries no grooming words."""
    if not shop_turn:
        return False
    if entry.get("domain") not in _SHOP_OFF_TOPIC_DOMAINS:
        return False
    return not (transcript_keywords & _GROOMING_CUES)


_KNOWLEDGE_INTENTS: frozenset[str] = (
    _OUTFIT_CHECK_INTENTS
    | _SHOPPING_INTENTS
    | _LIVE_SHOP_INTENTS
    | _STYLE_EXPLORATION_INTENTS
    | frozenset({"suggest_improvements", "coaching_read", "brand_preference"})
)


def _derive_coaching_moment(context: dict[str, Any]) -> str:
    """Map (fsm_state, intent, camera_active, transcript) -> coaching_moment.

    Rule order matters; first match wins. Per Phase 2 plan §3.4 step 1, the
    intent-first rule for outfit_check fires regardless of camera_active —
    camera state is set via the WebSocket sidecar AFTER intent classification
    on the first vision turn, so gating on camera_active would mis-classify
    turn 1.
    """
    intent = context.get("intent")
    # FSM state values are lowercase (`EuraState.*.value`, e.g. "coaching_clothing"); the
    # live doors pass `self.fsm.state.value`. Compare case-insensitively so a differently
    # cased state (or an uppercase enum NAME) still matches (C9 casing fix).
    fsm_state = (context.get("current_state") or "").lower()
    camera_active = bool(context.get("camera_active", False))

    if intent in _OUTFIT_CHECK_INTENTS:
        return "outfit_check"
    if fsm_state == "coaching_clothing" and camera_active:
        return "outfit_check"

    transcript = (context.get("transcript") or "").lower()
    # Token intersection, not substring containment — see the note on _SHOPPING_KEYWORDS.
    # `_tokenize` is the same tokenizer the entry keywords were built with, so the shopping
    # heuristic reads the transcript the way the rest of the selector does. The "$" test
    # stays a raw containment check: it is a symbol, and the tokenizer drops it.
    has_shopping_kw = bool(_tokenize(transcript) & _SHOPPING_KEYWORDS) or "$" in transcript

    # A classified intent outranks a keyword guess. The keyword test used to be consulted
    # first, so a single incidental token decided the moment even when the classifier had
    # already said what the turn was: "what actually makes raw denim WORTH it" is a
    # style-education question that resolved to `shopping`, which then hard-filtered every
    # `education` entry out of the very turn that needed them. `worth` is a genuine token
    # there, so tokenizing alone does not fix it — the ordering does.
    #
    # _SHOPPING_INTENTS stays above both: that is the classifier saying "shopping"
    # outright, not a guess drawn from vocabulary.
    if intent in _SHOPPING_INTENTS:
        return "shopping"
    if intent in _STYLE_EXPLORATION_INTENTS:
        return "style_exploration"
    if has_shopping_kw:
        return "shopping"
    return "general"


def _allowed_actionability_levels(coaching_moment: str) -> set[str]:
    """Per spec §2.6 step 1.

    Returns the set of allowed actionability_level values for the given
    coaching_moment. Entries with no actionability_level skip this filter.
    """
    if coaching_moment == "outfit_check":
        return {"mirror_fix", "planning"}
    if coaching_moment == "style_exploration":
        # This branch was unreachable in production until `intent` was threaded through to
        # `_derive_coaching_moment`; every style question resolved to `general`, which
        # allows all five levels. Making it reachable therefore ACTIVATED a hard filter
        # that had never run, and anything this set omits is not "filtered" so much as
        # newly deleted from turns that used to see it.
        #
        # `mirror_fix` was added with the threading itself, to keep concrete
        # this-is-how-you-fix-it entries reachable on turns where someone is asking how
        # something works. `shopping` is here for the same reason and was missed then —
        # a 2026-08-17 measurement found 24 corpus entries carrying it, 15 of them
        # predating the threading, every one silently unreachable on style questions.
        # The damage was specific: "why is my cashmere sweater pilling" scored the
        # dedicated cashmere-pilling entry at 0.000 and answered from a laundry-detergent
        # entry instead.
        #
        # There is no reading where excluding it helps. "What fabric should I look for" is
        # a style question with a shopping actionability; the two are one turn, not two.
        # With both restored this set is permissive like `general`, which is exactly the
        # behaviour that existed before the threading and the behaviour the corpus was
        # authored and validated against. The value of the moment is the 1.5x domain
        # boost, not the filter.
        return {"education", "cultural_context", "planning", "mirror_fix", "shopping"}
    if coaching_moment == "shopping":
        return {"shopping", "mirror_fix", "cultural_context"}
    # general
    return {"mirror_fix", "planning", "education", "shopping", "cultural_context"}


def _allowed_coaching_surfaces(fsm_state: str | None) -> set[str] | None:
    """Per spec §2.6 step 2.

    None = no surface filter (every entry passes). Entries with no
    coaching_surface always pass the filter.
    """
    # FSM state values are lowercase (EuraState.*.value); normalize so a differently
    # cased state still matches (C9 casing fix — this filter was silently dead in prod
    # because callers pass "coaching_clothing" while the literals were uppercase).
    fsm_state = fsm_state.lower() if isinstance(fsm_state, str) else fsm_state
    if fsm_state == "coaching_clothing":
        return {"clothing", "footwear"}
    if fsm_state == "coaching_accessories":
        return {"accessories"}
    if fsm_state == "coaching_grooming":
        return {"grooming"}
    if fsm_state == "building_outfit":
        return {"clothing", "footwear", "occasion", "accessories"}
    return None


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

# Keyword-distinctiveness (IDF) weighting — Round 4, Step 4b.
#
# The pre-IDF keyword score was |overlap| / sqrt(|entry_keywords|): every matched
# keyword counted 1, so common tokens ("cuff", "jacket", "denim", "pants") let
# context-type entries (brand/trend/cultural) bleed onto any turn that happened to
# name a garment. We now weight each matched keyword by its inverse document
# frequency across the corpus, so distinctive tokens (a brand name, "olive",
# "layering") dominate and common garment words contribute near-nothing.
#
# idf(kw) = log(N / (1 + df[kw])), floored at _IDF_MIN. A keyword in df≈1 entry
# scores ~log(N/2) (~4.9 on the 274-entry corpus); a token in 50 entries scores
# ~1.7; a token in nearly every entry floors at _IDF_MIN. The floor keeps a
# matched-but-common keyword contributing a sliver (so Commit-1 never newly
# suppresses an on-topic entry — that precision work is the Commit-2 context
# gate + retuned min_relevance), while distinctive keywords outweigh it ~60-100x.
_IDF_MIN: float = 0.05

# Weight on the slug-topicality addend in `_score_entry` — see the block there for the
# defect it addresses and the measurement behind the value. Named and separate because
# the useful range is narrow: 0.25 recovers 16 of 28 expected entries across the labeled
# cases, 0.5 recovers 15, 1.0 recovers 14.
_SLUG_TOPICALITY_WEIGHT: float = 0.25

# ---------------------------------------------------------------------------
# S1 — the vision read as a scoring input
#
# THE SELECTOR HAS NEVER SEEN THE PHOTO. It scores on transcript keywords, occasion, taste
# direction and coaching moment; the only thing it reads about the camera is the BOOLEAN
# `camera_active`. The read feeds the coaching prompt and the selector feeds the coaching
# prompt, and the two never meet.
#
# So on a frame whose read names a heavy trouser break, the proportion entries -- which exist,
# and are good -- cannot score, because nothing in the transcript says "break" and the only
# thing that knows about it is an artifact the selector does not open. Salience is a wiring
# problem before it is a taste problem, and this is the wire.
#
# THE CONTEXT ALREADY CARRIES THE READ. `_build_coaching_context` puts `verdict` (the whole
# reasoner artifact) and `cv_output` into the dict, `build_coaching_prompt` passes that dict
# to `select_knowledge` verbatim, and this function has been ignoring both. Nothing upstream
# changes.
_S1_FLAG = "EURA_S1_VISION_SELECTOR"

#: Weight on the vision addend. POSITIVE-ONLY BY CONSTRUCTION: it can only raise a score, so
#: at a fixed `min_relevance` it can admit an entry and never suppress one. The failure mode
#: is dilution of the top 3, not starvation -- which is why this round does not touch
#: `min_relevance` (0.4 since Step 4b, not the 0.08 three documents still say) or
#: `max_entries`. If the measurement says the cap must move, that is its own flagged change.
_VISION_WEIGHT: float = 0.35


def _s1_enabled() -> bool:
    """Read at call time, not import time, so a test can flip it without a reload."""
    return os.getenv(_S1_FLAG, "on").lower() not in ("0", "false", "no", "off")


def _vision_terms(context: dict[str, Any]) -> set[str]:
    """Every word the READ recorded about what is in the frame.

    MIRRORS `harness/grounding._perception_terms` KEY FOR KEY, and `test_selector_vision`
    parses that function with `ast` and fails on any divergence. Two answers to "what did the
    read say" is how three defects reached production last round, and the harness scores the
    same artifact this scores.

    Reads `perception` rather than the whole artifact on purpose: `verdict_block` and
    `situation_block` are JUDGMENTS about the frame rather than records of it, and scoring
    retrieval on her own conclusions would feed her opinion back to herself as evidence.

    Empty on a turn with no read, which is the flag-off path and the honest degenerate one.
    """
    terms: set[str] = set()
    verdict = context.get("verdict")
    if isinstance(verdict, dict):
        perception = verdict.get("perception")
        if isinstance(perception, dict):
            for garment in perception.get("garments") or []:
                if not isinstance(garment, dict):
                    continue
                for key in ("role", "description", "colorway", "pattern", "material"):
                    terms.update(_tokenize(str(garment.get(key) or "")))
                for key in ("colors", "fit_descriptors"):
                    for entry in garment.get(key) or []:
                        terms.update(_tokenize(str(entry)))
            for entry in perception.get("palette") or []:
                terms.update(_tokenize(str(entry)))
    # `cv_output` is the same sight, in the shape `_sight_context` hands to the prompt. It is
    # read alongside rather than instead of the artifact because the two are populated by
    # different stages and a turn can have either.
    for item in context.get("cv_output") or []:
        if isinstance(item, dict):
            for value in item.values():
                if isinstance(value, str):
                    terms.update(_tokenize(value))
        elif isinstance(item, str):
            terms.update(_tokenize(item))
    return terms


def _context_anchor_ok(entry: dict[str, Any], context_min_coverage: float) -> bool:
    """Soft anchor gate: context-type entries must clear `context_min_coverage`
    on their IDF-weighted coverage_score (set by _score_entry). Directive entries
    always pass (they carry occasion/actionability anchors of their own). Reads
    coverage_score off the entry; defaults to 0.0 if absent (defensive — an entry
    that never reached keyword scoring this turn was not going to be selected)."""
    if entry.get("type") != "context":
        return True
    return entry.get("coverage_score", 0.0) >= context_min_coverage


# Corpus-keyed memo helpers, shared by the IDF map and the occasion vocabulary.
#
# `id(entries)` alone is NOT a safe key, and the length component does not rescue it:
# a short-lived list can be garbage collected and a new list can reuse its id at the
# same length, so the lookup hits and returns a DIFFERENT corpus's cached value. That
# is not theoretical — `services/reasoner/knowledge.py::fire_knowledge` builds a fresh
# domain-filtered candidate list on every call, twice per photo (verdict scope and fit
# scope), so a collision hands one phase the other phase's IDF weights or occasion
# vocabulary. Caught by a test that passed alone and failed inside its own file.
#
# Storing the list beside the value and checking identity closes it two ways: the
# `is` check rejects a stale hit, and holding the reference keeps that id from being
# reused while the entry is live. The cache is cleared wholesale past a small bound so
# retained references cannot accumulate — these are cheap to recompute (one pass) and
# the production path reuses one stable corpus list, so eviction is rare.
_CORPUS_CACHE_LIMIT: int = 32


def _corpus_cache_get(cache: dict, entries: list[dict[str, Any]]):
    hit = cache.get((id(entries), len(entries)))
    if hit is not None and hit[0] is entries:
        return hit[1]
    return None


def _corpus_cache_put(cache: dict, entries: list[dict[str, Any]], value):
    if len(cache) >= _CORPUS_CACHE_LIMIT:
        cache.clear()
    cache[(id(entries), len(entries))] = (entries, value)
    return value


# Memoized (N, idf_map) per corpus. Keyed on (id(entries), len(entries)) — the
# store hands back the same cached list object every turn, so this computes once
# at first use and is reused thereafter (NOT per turn). Tests that pass a fresh
# entries list recompute once for that list; id-reuse after GC is guarded by the
# length component and is harmless (recompute, same result).
_IDF_CACHE: dict[tuple[int, int], tuple[int, dict[str, float]]] = {}


def _corpus_idf(entries: list[dict[str, Any]]) -> tuple[int, dict[str, float]]:
    """Return (N_entries, idf_map) for the corpus, memoized.

    `df[kw]` = number of entries whose `_precomputed_keywords` contains `kw`.
    `idf_map[kw]` = max(_IDF_MIN, log(N / (1 + df[kw]))). Deterministic, no LLM,
    one pass over the corpus — stays inside the selector's <10ms budget because
    it runs once per corpus, not once per turn.
    """
    cached = _corpus_cache_get(_IDF_CACHE, entries)
    if cached is not None:
        return cached
    n = len(entries)
    df: dict[str, int] = {}
    for e in entries:
        kws = e.get("_precomputed_keywords")
        if not kws:
            continue
        for kw in kws:
            df[kw] = df.get(kw, 0) + 1
    idf_map = {kw: max(_IDF_MIN, math.log(n / (1 + c))) for kw, c in df.items()} if n else {}
    return _corpus_cache_put(_IDF_CACHE, entries, (n, idf_map))


# Memoized occasion vocabulary per corpus, same cache idiom (and same rationale) as
# _IDF_CACHE above: the store hands back the same cached list object every turn, so this
# computes once at first use, not per turn.
_OCCASION_VOCAB_CACHE: dict[tuple[int, int], frozenset[str]] = {}


def _corpus_occasion_vocab(entries: list[dict[str, Any]]) -> frozenset[str]:
    """Every occasion token the corpus can actually match, normalized.

    The membership set for the soft-fallback in `select_knowledge`: an extracted occasion
    outside this set cannot match any entry, so gating on it can only empty the corpus.

    Excludes "any" — that is a wildcard on the entry side, not a vocabulary member. An
    occasion of literally "any" is therefore treated as out-of-vocab and degrades to None,
    which is the same outcome by a different route ("any" entries pass either way).
    """
    cached = _corpus_cache_get(_OCCASION_VOCAB_CACHE, entries)
    if cached is not None:
        return cached
    vocab: set[str] = set()
    for e in entries:
        conditions = e.get("conditions")
        if not isinstance(conditions, dict):
            continue
        for token in conditions.get("occasion") or []:
            norm = _normalize_occasion(token)
            if norm and norm != "any":
                vocab.add(norm)
    return _corpus_cache_put(_OCCASION_VOCAB_CACHE, entries, frozenset(vocab))


def resolve_occasion(value: Any, entries: list[dict[str, Any]]) -> tuple[str | None, bool]:
    """Normalize an occasion and fall back to None when this corpus cannot match it.

    Returns `(occasion, was_out_of_vocab)`. The single definition of "which occasion is
    this turn actually gated on", shared by `select_knowledge` and by any caller that
    re-derives a score for an already-selected entry.

    Sharing it is the point. `services/reasoner/knowledge.py::_score` recovers the scalar
    score for entries `select_knowledge` already returned; when the two disagreed about
    the occasion, every entry fired on an out-of-vocab turn was reported at 0.0 — the
    selection was right and the number attached to it was wrong, which is worse than
    either, because those scores are what the reasoner x-ray shows a reader.
    """
    norm = _normalize_occasion(value)
    if norm is None:
        return None, False
    vocab = _corpus_occasion_vocab(entries)
    if norm in vocab:
        return norm, False
    # THE CLASSIFIER OFTEN HANDS OVER A SENTENCE, NOT AN OCCASION. Prod 2026-09-10: "find me
    # some shirts for a wedding" and "m heading to my son's wedding" arrived as the occasion,
    # missed the vocabulary, degraded to None — and the wedding rules lost their gate while
    # an antiperspirant rule filled the slot. Recover a vocabulary occasion named INSIDE the
    # phrase, as whole words; the longest wins, and a tie between two different ones is
    # genuinely ambiguous, so it stays out-of-vocab.
    recovered = _occasion_named_in(norm, vocab)
    if recovered is not None:
        return recovered, False
    return None, True


def _occasion_named_in(phrase: str, vocab: frozenset[str]) -> str | None:
    """The single longest vocabulary occasion appearing as whole words in `phrase`, else None."""
    padded = f" {phrase} "
    hits = [v for v in vocab if f" {v} " in padded]
    if not hits:
        return None
    longest = max(len(v.split()) for v in hits)
    top = {v for v in hits if len(v.split()) == longest}
    return top.pop() if len(top) == 1 else None


def _score_entry(
    *,
    entry: dict[str, Any],
    transcript_keywords: set[str],
    allowed_act: set[str],
    allowed_surfaces: set[str] | None,
    coaching_moment: str,
    occasion: str | None,
    user_taste_directions: set[str],
    current_state: str | None = None,
    idf_map: dict[str, float] | None = None,
    vision_terms: set[str] | None = None,
    explain: bool = False,
):
    """Compute a relevance score. 0.0 means the entry was filtered out.

    `current_state`: optional FSM state. When the user is actively in a
    coaching FSM state (camera-off COACHING_*), applies an actionability
    multiplier — see _ACTIONABILITY_FSM_MULTIPLIERS. Defaults to None so any
    caller that doesn't pass it keeps the prior scoring behavior. Grep
    confirms `select_knowledge` is the only call site today; the default is
    defensive insurance for future tests and callers.

    2026-05-29 Round 10b — `explain` (default False) is diagnostic scaffolding.
    When False, returns `float` exactly as before (byte-equivalent production
    path). When True, returns `(float, dict)` where the dict contains the
    per-field breakdown: hard-filter reason if any, keyword overlap set,
    domain/confidence/taste/actionability/surface contributions, and the
    final score. Used by tests/diagnose_selector_ranking.py to understand
    why canonical entries lose to adjacent ones on direct-definition queries.
    Nothing in production passes explain=True.
    """
    # Round 10b — accumulator dict, populated only when explain=True. The
    # extra dict assignment when explain=False is a no-op None check below.
    bd: dict[str, Any] | None = (
        {
            "filtered": None,
            "keyword_overlap": set(),
            "entry_keywords_total": 0,
            "keyword_score": 0.0,
            "domain": None,
            "domain_boost": 1.0,
            "confidence": None,
            "confidence_weight": 1.0,
            "taste_match": False,
            "taste_boost": 1.0,
            "actionability_level": None,
            "actionability_bias": 1.0,
            "surface_mismatch": False,
            "surface_penalty": 1.0,
            "vision_overlap": set(),
            "vision_score": 0.0,
            "final": 0.0,
        }
        if explain
        else None
    )

    # Hard filter — actionability
    entry_act = entry.get("actionability_level")
    if bd is not None:
        bd["actionability_level"] = entry_act
    if entry_act is not None and entry_act not in allowed_act:
        if bd is not None:
            bd["filtered"] = f"actionability:{entry_act} not in allowed={sorted(allowed_act)}"
            return 0.0, bd
        return 0.0

    # Surface bias — soft penalty (not hard gate) when the entry's
    # coaching_surface doesn't overlap with the FSM-allowed surfaces. This
    # was previously a hard `return 0.0` filter; the C1/C2 surfaces_when
    # expansion eval showed it was blocking 15/28 high-value entries from
    # ever surfacing during COACHING_CLOTHING (e.g. dark_rinse_denim and
    # date_outfit_calibration tagged `['occasion']` only). Same pattern as
    # the taste filter we softened earlier: a strong keyword match should
    # still win even if the entry's intended FSM surface doesn't line up.
    # Entries with no coaching_surface tag bypass this — only tagged
    # entries with a mismatch take the penalty.
    entry_surfaces = entry.get("coaching_surface")
    surface_mismatch = allowed_surfaces is not None and entry_surfaces and not (set(entry_surfaces) & allowed_surfaces)
    if bd is not None:
        bd["surface_mismatch"] = bool(surface_mismatch)

    # Conditions (directive entries only): occasion stays a hard gate (it's
    # a factual constraint — a "wedding" rule shouldn't surface for a "bar"
    # query). Taste was previously also a hard gate but caused legitimate
    # entries to silently disappear when the user's `synthesized_anchor`
    # didn't tokenize to the exact vocabulary on the entry — e.g. an anchor
    # of "Clean foundation with subtle elevation" misses an entry tagged
    # `taste_direction: ["minimalist"]` even though those describe the same
    # user. The qualitative eval (mirror_01 / Marcus) exposed this: minimalist
    # profile got 0 entries while streetwear/classic profiles got 5. Now a
    # taste match BOOSTS the score rather than gates retrieval — if the user
    # happens to share vocabulary with the rule's intended audience, the
    # entry surfaces higher, but a vocabulary miss no longer kills the
    # retrieval entirely.
    taste_match = False
    if entry.get("type") == "directive":
        # Type-guard: malformed entries with non-dict conditions (list, string)
        # must not raise AttributeError on .get() below. Per the selector's
        # "Never raises" contract, treat malformed conditions as absent.
        raw_conditions = entry.get("conditions")
        conditions = raw_conditions if isinstance(raw_conditions, dict) else {}
        # occasion: must overlap if entry constrains it and context provides it.
        # Normalized to the same shape as the incoming occasion (separators collapsed,
        # casefolded) so the two sides stop disagreeing on punctuation — `smart-casual`
        # here and `smart casual` from the classifier are the same occasion. Per-call for
        # the same reason the "any"-strip below is: keeps the change scoped to this
        # function, and it is trivial on the ~277-entry corpus.
        cond_occasions = conditions.get("occasion") or []
        if isinstance(cond_occasions, list):
            cond_occasions = [n for n in (_normalize_occasion(o) for o in cond_occasions) if n]
        # The incoming occasion is normalized here too, not only in `select_knowledge`, so
        # this function is self-contained: `_score_entry` is called directly by
        # `services/reasoner/knowledge.py::_score` and by the diagnostic probes, and those
        # callers pass a raw or differently-normalized occasion. Idempotent on an
        # already-normalized value, so the `select_knowledge` path pays nothing for it.
        occasion = _normalize_occasion(occasion)
        # 2026-06-16 Pass 3B guardrail: "any" is a true wildcard ONLY when it is
        # the sole token. Alongside specific occasions (e.g. ["office", "work",
        # "any"]) it's an authoring slip that would blanket-skip the hard gate and
        # leak the entry onto every occasion (Pass 3A: casual_office / hot_weather).
        # Drop it so both gates below operate on the specific tokens; a sole
        # ["any"] is left intact (unconstrained). Per-call (not load-time) keeps
        # the change scoped to this function — trivial on the ~277-entry corpus.
        if isinstance(cond_occasions, list) and "any" in cond_occasions and len(cond_occasions) > 1:
            cond_occasions = [o for o in cond_occasions if o != "any"]
        if (
            isinstance(cond_occasions, list)
            and cond_occasions
            and "any" not in cond_occasions
            and occasion is not None
            and occasion not in cond_occasions
        ):
            if bd is not None:
                bd["filtered"] = f"occasion:{occasion!r} not in cond={cond_occasions}"
                return 0.0, bd
            return 0.0
        # Defect #6: occasion ABSENT + directive gated entirely to discrete events
        # -> suppress. A directive whose every occasion is in _OCCASION_GATED_EVENTS
        # (no register tag, no 'any') has no anchor on a cold turn and otherwise
        # leaks (e.g. meeting_parents onto a color question). Everyday-register and
        # 'any'/null-occasion directives skip this and pass through unchanged. Subset
        # semantics (not "any member") so a mixed event+register entry still fires.
        if (
            occasion is None
            and isinstance(cond_occasions, list)
            and cond_occasions
            and "any" not in cond_occasions
            and {str(o).lower() for o in cond_occasions} <= _OCCASION_GATED_EVENTS
        ):
            if bd is not None:
                bd["filtered"] = f"occasion:None entry-event-gated cond={cond_occasions}"
                return 0.0, bd
            return 0.0
        # taste_direction: soft boost, not a gate. Flag the match here and
        # apply the multiplier below alongside domain/confidence weights.
        cond_taste = conditions.get("taste_direction") or []
        if (
            isinstance(cond_taste, list)
            and cond_taste
            and "any" not in cond_taste
            and user_taste_directions
            and _taste_overlaps(cond_taste, user_taste_directions)
        ):
            taste_match = True
    if bd is not None:
        bd["taste_match"] = taste_match

    # Keyword match score — count overlap with pre-computed keyword set
    # Round 12 (2026-05-29) — denominator switched from len(entry_keywords) to
    # sqrt(len(entry_keywords)) to lift comprehensive canonical entries above
    # lean adjacent ones. The Round 10b diagnostic showed canonical "the entry
    # about X" entries were losing because their thoroughness (comprehensive
    # surfaces_when listing every related brand / synonym) inflated the
    # denominator below adjacent entries that happened to match the same
    # tokens. Round 11's sweep across 15 queries confirmed sublinear scoring
    # lifts 1 of 4 broken canonicals into top-3, widens the control's lead
    # 3x, and produces zero false-positive wins across the 5 displacements
    # (3 actually move expected rules from KEYWORD_RETRIEVAL_CASES into top-3
    # that baseline missed). See tests/diagnose_selector_ranking.py --sweep
    # for the full data + verdict.
    entry_keywords: set[str] = entry.get("_precomputed_keywords") or set()
    overlap_set: set[str] = set()
    if entry_keywords and transcript_keywords:
        overlap_set = transcript_keywords & entry_keywords
        denom = math.sqrt(len(entry_keywords)) if entry_keywords else 0.0
        if idf_map is not None:
            # IDF-weighted overlap (Step 4b): each matched keyword counts by its
            # corpus distinctiveness, not a flat 1. Down-weights common garment
            # tokens that let context entries bleed; up-weights rare/distinctive
            # ones. Unknown keys fall back to the floor (defensive — idf_map is
            # built from the same _precomputed_keywords, so misses are rare).
            weighted = sum(idf_map.get(kw, _IDF_MIN) for kw in overlap_set)
            keyword_score = weighted / denom if denom else 0.0
        else:
            # Flat fallback — preserves prior behavior for diagnostic/test callers
            # that invoke _score_entry directly without an idf_map.
            keyword_score = len(overlap_set) / denom if denom else 0.0
    elif not transcript_keywords:
        # 2026-05-28 (Fix B Part 2): was 0.1, which scored EVERY entry on
        # domain+confidence when the turn had no real keywords — surfacing
        # irrelevant entries on no-signal input. 0.0 means a keyword-less transcript
        # selects nothing (Eura falls back to her general knowledge). Fashion turns
        # with real keywords are unaffected; conversational turns are also gated out
        # upstream by the intent check.
        keyword_score = 0.0
    else:
        keyword_score = 0.0

    # S1 — THE READ, SCORED AS ITS OWN DIMENSION AND NOT FOLDED INTO THE KEYWORDS.
    # Separate because the two answer different questions -- "what did he say" and "what is
    # he wearing" -- and because a vision term merged into `transcript_keywords` would be
    # invisible in the `explain=True` breakdown, which is the only way anyone can tell
    # whether this wire is carrying anything.
    #
    # ADDED AFTER `coverage_score` IS CAPTURED, deliberately, and for the reason the
    # topicality term below is: the context anchor gate asks "does this entry cover enough of
    # what he SAID to belong here", and letting the photo answer that question would loosen a
    # precision gate with a signal it was never calibrated against.
    vision_score = 0.0
    vision_overlap: set[str] = set()
    if vision_terms and entry_keywords:
        vision_overlap = vision_terms & entry_keywords
        _denom = math.sqrt(len(entry_keywords))
        if vision_overlap and _denom:
            _weighted = sum((idf_map or {}).get(kw, _IDF_MIN) for kw in vision_overlap)
            vision_score = _VISION_WEIGHT * (_weighted / _denom)
    if bd is not None:
        bd["vision_overlap"] = set(vision_overlap)
        bd["vision_score"] = vision_score

    # Round 4 Step 4b: expose the normalized IDF-weighted overlap as
    # `coverage_score` on the entry — how well this entry's distinctive keywords
    # cover the turn, before domain/confidence/taste multipliers. Consumed
    # synchronously this turn by `_context_anchor_ok` (the context anchor gate);
    # nothing reads it across an await, so the in-place write on the shared,
    # corpus-cached entry dict (same idiom as `_precomputed_keywords`) is safe —
    # select_knowledge has no await points, and only entries that scored above
    # min_relevance (hence reached this computation this turn) are ever read.
    #
    # Deliberately captured BEFORE the topicality term below. The gate and the
    # ranking are separate questions — "does this entry cover enough of the turn to
    # belong here at all" versus "of the entries that belong, which is most on-topic" —
    # and keeping the topicality term out of the gate is what leaves the two
    # independently measurable. Feeding it into both was measured too: it buys one
    # extra entry across the labeled set and silently loosens the context gate
    # (119 cuts -> 107), which would make any later floor calibration a moving target.
    #
    # 2026-08-17 — normalized by the QUERY's distinctive mass, not by the entry's
    # keyword count. The old denominator, sqrt(len(entry_keywords)), is a property of
    # the ENTRY rather than of the match, so a fixed floor on it was arithmetically a
    # cap on how many keywords a context entry was allowed to have: at the old 1.1
    # floor and the corpus median topic-token IDF of 3.58, a context entry survived a
    # single-token match only while it carried <= 10 keywords. That is what was
    # silently blocking well-annotated context entries — not a mis-tuned threshold,
    # since ANY fixed floor on a length-normalized quantity encodes such a cap, and
    # lowering it only moves the cliff (0.8 -> <= 20 keywords) rather than removing it.
    #
    # Dividing by the query's own distinctive mass makes this a 0-1 fraction that means
    # what the field is named: how much of what the user actually asked about does this
    # entry cover. Adding keywords to an entry can no longer lower it — on the workwear
    # query every entry matching the same token scores 0.350 whether it carries 11 or 35
    # keywords — so the gate stops encoding an annotation-length policy.
    #
    # It also separates bleed from signal BETTER, which is the gate's actual job.
    # Measured: bleed (the 4a colour turn) tops out at 0.266 while on-topic entries
    # bottom out at 0.429 — a clean gap. On the old scale those ranges OVERLAPPED
    # (bleed reached 1.026, on-topic started at 0.547), which is exactly why the floor
    # had to sit at 1.1 and why it took good entries with it.
    query_mass = 0.0
    if transcript_keywords:
        if idf_map is not None:
            query_mass = sum(idf_map.get(kw, _IDF_MIN) for kw in transcript_keywords)
        else:
            # Flat fallback, matching the keyword-score branch above: with no idf_map
            # every token counts 1, so the query's mass is simply its token count.
            query_mass = float(len(transcript_keywords))
    if query_mass > 0 and overlap_set:
        if idf_map is not None:
            entry["coverage_score"] = sum(idf_map.get(kw, _IDF_MIN) for kw in overlap_set) / query_mass
        else:
            entry["coverage_score"] = len(overlap_set) / query_mass
    else:
        entry["coverage_score"] = 0.0

    # Slug topicality (2026-08-17). When several entries match the SAME tokens the
    # numerator above is identical, so rank falls entirely to sqrt(len(entry_keywords))
    # — i.e. to how many surfaces_when phrases the entry happens to carry. Thorough
    # annotation was therefore ranked worse: illegibility_as_peak_status_signal (30
    # keywords, one of the two best answers to its own query) sat at rank 5 BECAUSE it
    # was thorough, behind leaner entries matching the identical pair {quiet, luxury}.
    #
    # The entry's `rule` slug is a human-authored statement of what the entry is ABOUT,
    # and unlike surfaces_when its length is not a free variable an author can inflate.
    # Tokens shared with it are topicality evidence independent of annotation size, so
    # they are added rather than divided — dividing would re-introduce the very coupling
    # this exists to break.
    #
    # 0.25 is measured, not chosen: across the 12 labeled retrieval cases 0.25 recovers
    # 16/28 expected entries against a 13/28 baseline, where 0.5 gives 15 and 1.0 gives
    # 14 — a larger addend starts to swamp the keyword signal and favours entries whose
    # slug merely contains a common word. The alternative fix (capping the denominator)
    # measured worse on both axes: 14/28 recovered and a 67% blast radius against 19%.
    #
    # Known limit: the addend is constant within a group, so ordering AMONG slug-matchers
    # is still length-decided. This separates on-topic from off-topic; it does not fully
    # order the on-topic set.
    if overlap_set:
        # Lazy per-entry memo, same idiom as coverage_score above. The module contract is
        # that scoring never tokenizes per call, so this computes once per entry per
        # process against the corpus-cached dict, not once per turn.
        slug_tokens = entry.get("_slug_tokens")
        if slug_tokens is None:
            slug_tokens = _tokenize(str(entry.get("rule") or "").replace("_", " "))
            entry["_slug_tokens"] = slug_tokens
        slug_hits = overlap_set & slug_tokens
        if slug_hits:
            if idf_map is not None:
                keyword_score += _SLUG_TOPICALITY_WEIGHT * sum(idf_map.get(kw, _IDF_MIN) for kw in slug_hits)
            else:
                # Flat fallback, mirroring the keyword-score branch above so diagnostic
                # and test callers without an idf_map stay on a consistent scale.
                keyword_score += _SLUG_TOPICALITY_WEIGHT * len(slug_hits)

    if bd is not None:
        bd["keyword_overlap"] = overlap_set
        bd["entry_keywords_total"] = len(entry_keywords)
        bd["keyword_score"] = keyword_score

    # If transcript has keywords but none overlap and we're not in the fallback
    # branch, this entry is irrelevant.
    if transcript_keywords and entry_keywords and not (transcript_keywords & entry_keywords):
        if bd is not None:
            bd["filtered"] = "no_keyword_overlap"
            return 0.0, bd
        return 0.0

    # Domain boost — align coaching moment with entry domain
    domain = entry.get("domain")
    domain_boost = 1.0
    if domain in _DOMAIN_BOOSTS.get(coaching_moment, frozenset()):
        domain_boost = 1.5

    # Confidence weight — per plan §3.4 widened range (3x spread)
    confidence = entry.get("confidence", "medium")
    confidence_weight = _CONFIDENCE_WEIGHTS.get(confidence, 1.0)

    # Taste-match boost — slightly above 1.0 so a profile-aligned entry
    # outranks a profile-neutral peer with similar keyword overlap, but small
    # enough not to overwhelm domain/confidence signal. Calibrated so an
    # entry that matches taste tops a peer that doesn't on ties.
    taste_boost = _TASTE_MATCH_BOOST if taste_match else 1.0

    # Actionability bias during active coaching (Step 1b — see comment block
    # on _ACTIONABILITY_FSM_MULTIPLIERS). Camera-off COACHING_* states fall
    # through to coaching_moment="general" with no hard filter; this soft
    # multiplier ranks mirror_fix/planning above cultural_context/education
    # in those cases without changing the camera-on outfit_check path.
    actionability_bias = 1.0
    _cur = current_state.lower() if isinstance(current_state, str) else current_state
    if _cur in _ACTIVE_COACHING_STATES and entry_act is not None:
        actionability_bias = _ACTIONABILITY_FSM_MULTIPLIERS.get(entry_act, 1.0)

    # Surface mismatch soft penalty (see comment on entry_surfaces filter).
    surface_penalty = _SURFACE_MISMATCH_PENALTY if surface_mismatch else 1.0

    # S1 — THE VISION TERM RIDES THE SAME MULTIPLIERS AS THE KEYWORD TERM, added before them
    # rather than bolted onto the product. An entry retrieved because of the photo should
    # still be subject to domain boost, confidence weight and taste fit; a vision addend
    # applied after them would let a low-confidence entry win on a garment word.
    #
    # This is also what lets the read retrieve an entry the transcript could never reach:
    # "how's this look" has no keywords, `keyword_score` is 0.0, and a heavy break in the
    # read is the only signal on the turn. That case is the whole reason S1 exists.
    final = (
        (keyword_score + vision_score)
        * domain_boost
        * confidence_weight
        * taste_boost
        * actionability_bias
        * surface_penalty
    )
    if bd is not None:
        bd["domain"] = domain
        bd["domain_boost"] = domain_boost
        bd["confidence"] = confidence
        bd["confidence_weight"] = confidence_weight
        bd["taste_boost"] = taste_boost
        bd["actionability_bias"] = actionability_bias
        bd["surface_penalty"] = surface_penalty
        bd["final"] = final
        return final, bd
    return final


_DOMAIN_BOOSTS: dict[str, frozenset[str]] = {
    "outfit_check": frozenset({"proportion", "fit", "color_application", "footwear", "fabric"}),
    "style_exploration": frozenset(
        {
            "aesthetic_framework",
            "cultural_pattern",
            "cultural_reference",
            "trend_lifecycle",
            "brand_positioning",
        }
    ),
    "shopping": frozenset({"brand_positioning", "fabric", "trend_lifecycle"}),
    "general": frozenset(),
}

_CONFIDENCE_WEIGHTS: dict[str, float] = {
    "high": 1.5,
    "medium": 1.0,
    "low": 0.5,
}

# Multiplier applied when the entry's conditions.taste_direction overlaps with
# the user's synthesized_anchor + user_phrasing tokens. Soft boost rather than
# hard gate (see comments in _score_entry). Small enough that a strong-keyword
# off-taste entry can still beat a weak-keyword on-taste one — keyword density
# is the primary relevance signal; taste is a tiebreaker.
_TASTE_MATCH_BOOST: float = 1.3


# Multiplicative bias on the actionability axis when the user is actively in
# a coaching FSM state (camera-off COACHING_CLOTHING, COACHING_ACCESSORIES,
# COACHING_GROOMING). The existing `_allowed_actionability_levels` hard filter
# only catches camera-on outfit_check; these states otherwise fall through to
# coaching_moment="general" with no bias. The qualitative eval surfaced cultural
# entries (e.g. blundstone_chelsea_wearability_loop) ranking above on-topic
# planning entries (date_outfit_calibration_sweet_spot) in those cases — this
# closes the gap softly without changing the existing hard filter.
# Lowercase to match `EuraState.*.value` (the doors pass `self.fsm.state.value`); C9 casing fix.
_ACTIVE_COACHING_STATES: frozenset[str] = frozenset({"coaching_clothing", "coaching_accessories", "coaching_grooming"})

_ACTIONABILITY_FSM_MULTIPLIERS: dict[str, float] = {
    "mirror_fix": 1.5,
    "planning": 1.25,
    "cultural_context": 0.6,
    "education": 0.85,
    # shopping passes through at 1.0 — it's situational and shouldn't be
    # penalized during clothing/accessories coaching (user may pivot to a
    # purchase question mid-coaching).
}

# Multiplier applied when an entry's `coaching_surface` is set but doesn't
# overlap with the FSM-allowed surfaces (e.g. `['occasion']` only while user
# is in COACHING_CLOTHING). Soft penalty instead of the hard return-0 filter
# we had in iteration 1. Calibrated against the C1/C2 eval data:
#   - 2-token weak match (~0.10 base) × 0.6 → 0.060 → below min_relevance 0.08
#   - 3-token medium match (~0.18 base) × 0.6 → 0.108 → above min_relevance, surfaces
#   - 4-token strong match (~0.25 base) × 0.6 → 0.150 → surfaces comfortably
# So the penalty preserves the surface signal as a ranking nudge while
# letting strong keyword matches override the surface tag.
_SURFACE_MISMATCH_PENALTY: float = 0.6


# Defect #6 — discrete-event occasions. A directive whose conditions.occasion is
# ENTIRELY within this set (no everyday-register tag, no 'any') is gated to a
# specific event and must NOT surface on cold / no-occasion turns. Without this,
# the occasion hard-gate in _score_entry is skipped when occasion is None, letting
# event-specific directives leak (e.g. meeting_parents onto a color question).
# Exhaustive against the current corpus (audited 2026-06-10): only two directives
# qualify (meeting_parents_elevated_self_not_costume, summer_outdoor_wedding_guest_
# calibration). Everyday registers (casual/smart-casual/business-casual/formal/
# going-out/date/interview/office/work/seasonal) are deliberately EXCLUDED — they
# tag applicability, not a hard event gate.
#
# MAINTENANCE TRIGGER: when adding a new conditions.occasion value to entries.jsonl,
# ask "is this a discrete event (a specific situation), not an everyday register?"
# If yes, add the token here in the same commit — otherwise it will leak onto
# cold/no-occasion turns exactly the way meeting_parents did.
# Written in NORMALIZED form (separators collapsed to single spaces) because that is the
# shape `cond_occasions` is in by the time it is compared here. The corpus authors these
# with underscores ("meeting_parents"); if this set kept that spelling the subset test
# below would silently never match and every event-gated directive would start leaking
# onto cold turns again — the exact regression Defect #6 fixed.
_OCCASION_GATED_EVENTS: frozenset[str] = frozenset(
    {
        "meeting parents",
        "family event",
        "wedding",
        "summer wedding",
        "garden party",
        "outdoor event",
    }
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: P2-1 (CD live pass 1) — OXFORD IS A HOMOGRAPH AND THE CORPUS IS FULL OF SHOES.
#:
#: A turn mentioning "white oxford" (the SHIRT) returned three entries, all footwear:
#: oxford_closed_throat_formality_mechanism, black_oxford_evening_wear_split,
#: derby_over_oxford_for_non_suit_contexts. The whole three-entry budget went to shoe
#: rules, and the knowledge layer was 0% useful on the turn. It did not leak into
#: speech that time; a J3-class wrong rationale is one sampling away.
#:
#: This is the mirror of item_state's own limit: `_phrase_key` resolves `oxford` to
#: SHIRT, the selector resolved it to SHOE. Same homograph, two subsystems, opposite
#: answers.
#:
#: DISAMBIGUATED BY CONTEXT, not by picking a winner. Only a bare `oxford` with a
#: shirt cue nearby and no footwear cue is rewritten — so "black oxfords with the
#: navy suit" still reaches the footwear entries it should.
_SHIRT_CUE_RE = re.compile(
    r"\b(?:shirt|button|collar|cuff|sleeve|sleeves|tuck|tucked|untucked|placket"
    r"|under\s+(?:the|a|my)|over\s+(?:the|a|my))\b",
    re.I,
)
_FOOTWEAR_CUE_RE = re.compile(
    r"\b(?:shoe|shoes|boot|boots|footwear|sole|soles|lace|laces|derby|derbies"
    r"|loafer|loafers|brogue|brogues|sneaker|sneakers|toe|heel)\b",
    re.I,
)


def _disambiguate_oxford(transcript: str, tokens: set[str]) -> set[str]:
    """Re-point `oxford` at shirts when the turn is plainly about a shirt."""
    if "oxford" not in tokens:
        return tokens
    text = transcript if isinstance(transcript, str) else ""
    if _FOOTWEAR_CUE_RE.search(text) or not _SHIRT_CUE_RE.search(text):
        return tokens
    out = set(tokens)
    out.discard("oxford")
    out.add("shirt")
    return out


def _extract_keywords(transcript: str) -> set[str]:
    """Tokenize the user's transcript using the same rules the store applied
    to entries — guarantees identical token shape for set intersection."""
    return _disambiguate_oxford(transcript, _tokenize(transcript))


def _normalize(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    return s or None


# Separator runs — hyphen, underscore, or whitespace — collapsed to a single space.
_OCCASION_SEPARATORS = re.compile(r"[-_\s]+")


def _normalize_occasion(value: Any) -> str | None:
    """Match occasions on wording, not punctuation: 'Smart-Casual' == 'smart casual'.

    The context side and the entry side of the occasion gate are authored by different
    hands — the entry side by a human writing `entries.jsonl`, the context side by an LLM
    with no enum to conform to — so they disagree on punctuation constantly. Measured on
    the live corpus, that disagreement alone was costing the two largest buckets:
    'smart casual' matched 4 directives where 'smart-casual' matched 103, and
    'business casual' matched 0 where 'business-casual' matched 52.

    Deliberately narrow — separators only, no stemming and no synonym mapping. It closes
    the punctuation split, which is mechanical and safe; it does NOT try to decide that
    'brunch' means 'casual'. That is a vocabulary question, and the soft-fallback in
    `select_knowledge` is what keeps getting it wrong from costing anything.

    Same intent as `services/reasoner/floors.py::_normalise`, kept separate on purpose:
    that one strips every non-alphanumeric, which is more aggressive than this gate needs.
    """
    if not isinstance(value, str):
        return None
    s = _OCCASION_SEPARATORS.sub(" ", value.strip().lower()).strip()
    return s or None


def _user_taste_directions(taste_identity: Any) -> set[str]:
    """Extract user taste direction tokens from the taste_identity context.
    Returns an empty set when missing or malformed."""
    if not isinstance(taste_identity, dict):
        return set()
    anchor = taste_identity.get("synthesized_anchor")
    out: set[str] = set()
    if isinstance(anchor, str) and anchor.strip():
        # Cheap: keep stopwords out so substring matching against
        # cond.taste_direction is meaningful.
        out |= {tok for tok in _tokenize(anchor)}
    user_phrasing = taste_identity.get("user_phrasing")
    if isinstance(user_phrasing, list):
        for phrase in user_phrasing:
            if isinstance(phrase, str):
                out |= _tokenize(phrase)
    return out


def _taste_overlaps(cond_taste: list[str], user_directions: set[str]) -> bool:
    """True if any direction in cond_taste has a substring/token match against
    any user direction token."""
    for direction in cond_taste:
        if not isinstance(direction, str):
            continue
        dir_tokens = {tok for tok in _tokenize(direction) if tok not in _STOPWORDS}
        if dir_tokens & user_directions:
            return True
        # also try a substring match on the joined direction phrase
        joined = " ".join(user_directions)
        if direction.lower() in joined:
            return True
    return False


def _estimate_tokens(entry: dict[str, Any], modality: str) -> int:
    """Token estimate for the rendered output, delegated to the formatter so
    real entry size drives the budget. Text-mode entries with long guidance
    can exceed the fixed-constant approximation by 2x+ on real-corpus content,
    so we render once per selected entry (~5 entries per call, ~1ms total)."""
    return estimate_rendered_tokens(entry, modality)


# ---------------------------------------------------------------------------
# Celebrity-decode framework floor
# ---------------------------------------------------------------------------
#
# Keyword scoring is name-token driven, so "dress like <someone we have no
# entry for>" scores 0 against every entry and the selector correctly returns
# nothing person-specific. Without a floor, Eura then answers from bare
# base-model knowledge with no decode method. This post-selection step injects
# the generic `celebrity_style_decode_framework` so she at least has the 5-part
# method to structure the answer. It is orchestration, NOT a scoring change:
# it runs after select_knowledge, only on celebrity-style queries, and only
# when no person-specific decode already surfaced.

_CELEBRITY_FRAMEWORK_RULE = "celebrity_style_decode_framework"

# Transcript signals for a "dress like <someone>" question when the intent
# classifier didn't tag it `celebrity_style`. Kept tight (no bare "look like")
# to avoid false-firing on generic "I want to look like I tried" phrasing.
_CELEBRITY_QUERY_SIGNALS: tuple[str, ...] = (
    "dress like",
    "style like",
    "dress similar to",
    "'s style",
    "'s look",
    "\u2019s style",  # curly-apostrophe variants
    "\u2019s look",
)


def _is_celebrity_query(context: dict[str, Any]) -> bool:
    """True when the turn is a 'dress like <someone>' style question."""
    if context.get("intent") == "celebrity_style":
        return True
    transcript = (context.get("transcript") or "").lower()
    return any(sig in transcript for sig in _CELEBRITY_QUERY_SIGNALS)


def _has_celebrity_entry(entries: list[dict[str, Any]]) -> bool:
    """True if a person-specific decode already surfaced.

    The corpus has no `celebrity_decode` type; person decodes live under
    `domain == "cultural_reference"`. The framework itself is
    `domain == "aesthetic_framework"`, so it never counts as a celebrity entry
    here — which is what lets the floor fire when only the framework (or
    nothing) came back.
    """
    return any(e.get("domain") == "cultural_reference" for e in entries)


def _get_celebrity_framework_entry() -> dict[str, Any] | None:
    for e in get_entries():
        if e.get("rule") == _CELEBRITY_FRAMEWORK_RULE:
            return e
    return None


def apply_celebrity_framework_floor(
    context: dict[str, Any], selected_entries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Append the celebrity decode framework when a 'dress like X' query
    surfaced no person-specific decode. No-op otherwise. Never duplicates the
    framework if it already ranked in. Never raises — matches the selector's
    defensive contract; on any failure it returns the input unchanged."""
    try:
        if not _is_celebrity_query(context):
            return selected_entries
        if _has_celebrity_entry(selected_entries):
            return selected_entries
        if any(e.get("rule") == _CELEBRITY_FRAMEWORK_RULE for e in selected_entries):
            return selected_entries
        framework = _get_celebrity_framework_entry()
        if framework is not None:
            return [*selected_entries, framework]
    except Exception:
        logger.warning("celebrity framework floor-inject failed", exc_info=True)
    return selected_entries
