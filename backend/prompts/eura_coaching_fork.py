"""Coaching-prompt CLONE for the reasoning-multiplexer FORK (board #381).

DO NOT hand-edit the body of build_coaching_prompt_fork casually. It is a BYTE-COPY of
prompts.eura_coaching_system.build_coaching_prompt, taken at prod SHA
dee8b5fa939e9bd7eeb91aabe4bbf76d773ab35c (eura_coaching_system.py, 2026-07-22). Prod stays
byte-untouched; strip SLICES are applied HERE, to the clone, never to prod. See the drift ledger
at evals/reasoner/strip_audit/FORK_DRIFT.md and the byte-identity test in
tests/reasoner/test_fork_plumbing.py.

Fork discipline (board #359/#381): a genuine prod hotfix to build_coaching_prompt during the fork
window gets applied TWICE (here + prod) and noted in the commit message; the drift test enforces
that the clone stays a byte-copy of prod modulo the registry-declared strips (empty at commit 1).

The route hook lives at controller/eura_persona.get_system_prompt (~:790): flag ON + verdict
present -> build_coaching_prompt_fork; otherwise prod. Volatile eura_persona tails are guarded IN
PLACE (fork_strips_tail), not cloned, because eura_persona.py is the actively-edited surface.
"""

import os

from prompts.eura_coaching_system import (
    _CONDITIONAL_SECTIONS,
    _CORE_SECTIONS,
    _PROMPT_SECTIONS,
    BRAND_GRAPH_SECTION_TEMPLATE,
    FASHION_KNOWLEDGE_SECTION_TEMPLATE,
    _format_shop_products_for_prompt,
    _format_wardrobe_for_prompt,
    apply_celebrity_framework_floor,
    get_brand_graph,
    logger,
    rank_positive_terms,
    rank_terms,
    render_brand_graph_section_body,
    render_section_body,
    render_sourced_context_block,
    select_knowledge,
    strongest_meta,
)

# --- Fork activation + guard registry (board #381 Q1/Q4) -------------------------------
# EURA_COACHING_FORK_ENABLED is a SEPARATE flag, default OFF, not coupled to any
# reasoner/commerce/closet flag. Fork engages ONLY when the flag is on AND a verdict is
# present in the coaching context (verdict-present, full stop -- #370). No verdict =>
# today's prompt by construction (general_chat/fashion_q keep the full prompt).

_TRUTHY = ("1", "true", "yes", "on")

# The SINGLE registry of eura_persona.py tail-constant names the fork strips when active.
# Read by the guard (fork_strips_tail), iterated by the byte-identity test, indexed by
# FORK_DRIFT.md. EMPTY at commit 1 (plumbing strips nothing); slice 2 adds _LAYERING_ADD,
# _WEATHER_LAYER_16_1_* and _OCCUPATION_CALIBRATION here and wraps their append sites.
FORK_STRIPPED_TAILS: set[str] = set()

# ⛔ PROHIBITION (board #383 §2): the fork MUST NEVER mutate the imported _PROMPT_SECTIONS.
# It is a SHARED REFERENCE with prod — a pop/del/setdefault inside the fork would change PROD's
# prompt for the life of the process, the one outcome this whole structure exists to prevent, and
# it would surface as an order-dependent test failure rather than obvious prod damage. Whole-block
# strips (slice 1, and any section override at slices 4-6) are FILTERED COPIES BUILT PER CALL — a
# fresh mapping/comprehension excluding these keys — never a mutation of the imported dict.
# Enumerable, same pattern as the tails; the immutability test snapshots prod _PROMPT_SECTIONS,
# renders the fork, and asserts it unchanged (a strip is a FILTERED COPY, never a mutation).
#
# EMPTY — SLICE 1 REVERTED (board #442 §1 → #444 decision 1, Option A). styling_knowledge was
# stripped WHOLE, but the section is a MIXED bundle: garment mechanics (genuinely duplicated in B,
# fine to strip) AND founder COACHING RULES that B cannot supply — confidence-tier hedging
# ("probably faux at this price point"), acts-not-explains delivery discipline, elevation-over-
# validation, accessories-first ordering, the voice-mode camera offer, the missing-item bridge.
# Items 1-2 are the "phrasing discipline by confidence tier" the root CLAUDE.md marks as protected.
# Per #438 the fork changes ONLY THE BRAIN, so stripping those rules made "the fork keeps Marcus's
# coaching rules" FALSE — a correctness bug, not a tradeoff. Marcus took Option A: un-strip the
# whole section now (~2,222 tokens, cost deprioritized) and split it later (backlog P3.1) so the
# strip is mechanics-only. The MECHANISM stays; P3.1 is a registry edit, not a rebuild.
FORK_STRIPPED_SECTIONS: set[str] = set()

# Pointer-orphan rewrites (board #370 standing rule: a strip can orphan a POINTER, not just a rule).
# When a stripped section is cross-referenced from a section that STAYS, the surviving reference must
# be rewritten in the SAME slice or the surviving rule silently weakens. Applied to the fork prompt
# body after assembly (never touches prod). SLICE 1: reasoning_moments says "(see STYLING KNOWLEDGE)".
# The rewrite must be REFERENT-FREE (board #392 §2): the fork is assembled the same way on every
# fork-active turn, including chat handlers that inject NO verdict content, so a rewrite pointing at
# "the verdict" would orphan itself again on chat turns and contaminate the Round-7 read. So the
# boundary reasoning_moments drew ("this is not theory") is re-expressed as a self-contained delivery
# instruction that is sound whether or not verdict content is present on the turn.
#
# EMPTY — the one entry existed ONLY because slice 1 removed the section reasoning_moments points at.
# Un-stripping styling_knowledge (board #444 decision 1) un-orphans "(see STYLING KNOWLEDGE)", so
# keeping the rewrite would be unmirrored divergence from prod for no reason: the pointer resolves
# again. It comes back with P3.1 only if the mechanics/rules split removes the referenced heading.
FORK_POINTER_REWRITES: dict[str, str] = {}

# ---------------------------------------------------------------------------
# CLUSTER R COMMIT B (board #377 §3, ordered #520, semantics ruled at #522).
# ---------------------------------------------------------------------------
# #377 names CLAUSES, not sections: "reasoning_moments' JUDGMENT CLAUSE, disagreement_register's
# REASON CONTENT plus branch gate, and _OPINION_HOLD_22's MANDATE". That distinction is the whole
# design, and SLICE 1 IS THE PRECEDENT FOR WHY: styling_knowledge was stripped WHOLE, turned out to
# be a mixed bundle of B-duplicated mechanics AND founder coaching rules B cannot supply, and had to
# be reverted as a correctness bug (#442 §1 -> #444 decision 1).
#
# Both of these sections are mixed bundles too:
#   reasoning_moments      — the invent-a-reason mandate (goes) + the DELIVERY DISCIPLINE (stays):
#                            one clause INSIDE the pick, never appended, never a lesson, twice a
#                            conversation then drop. The reasoner supplies the reason's CONTENT; it
#                            has nothing to say about how a sentence is shaped.
#   disagreement_register  — the composed "[your pick] would've been [reason]" (goes) + the BACKOFF
#                            behaviour and the ACKNOWLEDGMENT form (stay). CD ruled at #522 that the
#                            "plausible, not your first pick" lines stay as acknowledgment.
#
# So this is surgical text replacement on the assembled fork body — same mechanism and same
# never-touches-prod property as the pointer rewrites above, applied for a different reason, hence a
# separate map so the intent stays legible in the history.
#
# TURN-INVARIANT, deliberately: the fork body is assembled identically on EVERY fork-active turn,
# including chat turns carrying no verdict (the #392 §2 constraint recorded above). So each
# replacement must be sound whether or not a worked-out reason is present this turn — "if a reason
# has been worked out for you, say that one" is true either way, where "say the reason above" would
# orphan itself on a bare chat turn.
FORK_REASON_REWRITES: dict[str, str] = {
    # reasoning_moments' judgment clause. Keeps the shape instruction, drops the mandate to compose a
    # reason from scratch — which on a verdict turn directly contradicts CHOOSE_RULE's "do not say a
    # fix, a fault or a strength that is not in the read above".
    "These examples show the shape, not the content. Don't repeat them. Generate your own reason "
    "from the actual pieces in front of you.": "These examples show the shape, not the content. Don't repeat them. "
    "IF A REASON HAS ALREADY BEEN WORKED OUT FOR YOU THIS TURN, SAY THAT ONE — in your own words, "
    "but do not compose a different one because it scans better. Only when no reason has been handed "
    "to you do you build one from the pieces in front of you.",
    # disagreement_register's reason content. The acknowledge-then-steer FORM stays; what changes is
    # where the "why" comes from. Marcus #522: never redirect him back toward his usual lane.
    "If their idea is plausible — not wrong, just not your first pick — acknowledge it can work, "
    "then say why you'd go a different way.": "If their idea is plausible — not wrong, just not your first pick — acknowledge it can work, "
    "then say why you'd go a different way, USING THE REASON YOU WERE GIVEN rather than inventing "
    "one. And a choice being unlike his usual style is NOT a reason to go a different way — say it "
    "is a departure, mean it, and help him wear it well.",
}


def coaching_fork_enabled() -> bool:
    """True iff reasoned coaching is on. Default OFF.

    NAMING (board #505): "fork" retires as a name — it describes a branch that is meant to disappear,
    and giving it a permanent noun would enshrine a distinction we are trying to erase. The flag is
    EURA_REASONED_COACHING; the coaching path itself gets no new noun, because when this is permanent
    there is nothing left to distinguish. The function keeps its name until Tier 2 (post-Aug-7), so
    this change is env-var-only and touches no call site.

    SCOPE: BOTH DOORS. This docstring used to say the text door always got the PROD brain, which was
    true at the first flip (board #463 F7) and became FALSE at board #483/#488, when the text attach
    was routed through receive_invocation_frame and the text rating turn began running the fork
    synchronously. It sat here wrong long enough for a review to catch it (#497) — anyone auditing
    flag scope was reading a lie about which surfaces the flag governs.

    The two doors differ in SHAPE, not in whether the fork engages:
      VOICE — two-beat. The reasoner is pre-warmed at frame arrival and the considered read is voiced
        on a later beat; a failure just means the fork sits that beat out.
      TEXT  — synchronous. The turn waits for the fork and answers once, complete; there is no later
        beat and no fallback, so a failure is a failed turn that says so.
    """
    # BOTH NAMES ARE READ, AND THAT IS DELIBERATE (board #505 naming ruling).
    #
    # EURA_REASONED_COACHING is the name going forward: "fork" describes which BRANCH you are on,
    # which stops being a meaningful thing to say the day this is permanent. But the OLD name is what
    # is currently set on the Railway deploy, and this flag being ON is the whole product right now.
    # Reading only the new name would have silently turned the reasoner off in prod at the next
    # deploy — a rename that ships as an outage. So: new name wins if set, old name still works, and
    # the old one can be deleted from Railway once the new one is in.
    for var in ("EURA_REASONED_COACHING", "EURA_COACHING_FORK_ENABLED"):
        val = os.getenv(var)
        if val is not None:
            return val.strip().lower() in _TRUTHY
    return False


def verdict_present(coaching_context: dict | None) -> bool:
    """True iff a complete verdict artifact is on the context. None (or missing) => False.
    A partial artifact never lands here: B failure yields None per the fail-loud precedent
    (#381 Q2), so a truthy value is a complete artifact dict."""
    return bool((coaching_context or {}).get("verdict"))


def fork_active(coaching_context: dict | None) -> bool:
    """The route/guard predicate: flag on AND verdict present. When False the prod path and
    all prod tails render unchanged -- the flag-off / verdict-absent byte-identity property."""
    return coaching_fork_enabled() and verdict_present(coaching_context)


def fork_strips_tail(name: str, coaching_context: dict | None) -> bool:
    """True iff the fork should OMIT the eura_persona tail constant `name` on this turn.
    Guards are commented with a ref to board #381 at their append sites (slice 2+)."""
    return fork_active(coaching_context) and name in FORK_STRIPPED_TAILS


def build_coaching_prompt_fork(context: dict, *, disable_knowledge_injection: bool = False) -> str:
    """
    Assembles the coaching prompt from dict sections + runtime context.

    `disable_knowledge_injection` (keyword-only, default False): when True, skip
    the fashion-knowledge selector and brand-graph detection entirely so the
    assembled prompt has no knowledge layer. Used by the A/B eval harness
    (tests/knowledge_layer/ab_eval.py) to produce a baseline prompt; production
    callers leave it False.

    Conditionally includes/excludes situational sections based on context:
    - voice_mode: only when camera is off
    - escalation: only in coaching_* FSM states
    - proactive_context: always (lightweight)
    - taste_identity: gated on confidence + non-empty anchor
    - consultation_opener: only on the turn where the gate fired

    The personality core (~9K chars) is always included. Situational blocks
    add ~1-3K when relevant. Total prompt is ~12-15K chars depending on
    context, down from a fixed ~18K.
    """
    # Fashion knowledge selection (Phase 2). The rendered body is built here
    # and injected into the volatile SESSION CONTEXT block below the cache
    # marker — keeps the cached prefix byte-identical across turns and
    # preserves Phase 1's prompt caching. Wrapped in try/except so a
    # selector regression never silences coaching; falls back to empty,
    # which then drops the section entirely.
    # `disable_knowledge_injection` is the A/B baseline path (tests/knowledge_layer/
    # ab_eval.py): skip ALL knowledge injection so the baseline prompt isolates the
    # effect of the fashion + brand layers. Default False — production callers are
    # unaffected.
    if disable_knowledge_injection:
        selected_entries = []
        brand_records = []
    else:
        try:
            selected_entries = select_knowledge(context)
        except Exception as e:
            logger.warning(f"fashion_knowledge selection failed: {e}", exc_info=True)
            selected_entries = []
        # Celebrity-decode floor: when the user asks to dress like someone we have
        # no specific entry for, inject the generic decode framework so Eura has a
        # method instead of bare base-model knowledge. Single call; all logic lives
        # in knowledge_selector.apply_celebrity_framework_floor (defensive, no-op
        # for non-celebrity queries).
        selected_entries = apply_celebrity_framework_floor(context, selected_entries)
        # Brand graph — surface eura_take + skip_categories for any known brand the
        # user named this turn. Mirrors the fashion-knowledge path: defensive (a
        # detection failure never silences coaching), modality-aware, and injected
        # into the volatile SESSION CONTEXT region below so the cached prefix stays
        # byte-identical across turns. Detection is a cheap word-boundary regex.
        try:
            brand_records = get_brand_graph().detect_brands_in_text(context.get("transcript", "") or "")
        except Exception as e:
            logger.warning(f"brand_graph detection failed: {e}", exc_info=True)
            brand_records = []

    modality = context.get("modality", "voice")
    fashion_knowledge_body = render_section_body(selected_entries, modality) if selected_entries else ""
    brand_graph_body = render_brand_graph_section_body(brand_records, modality) if brand_records else ""

    # Assemble personality sections conditionally
    sections = list(_CORE_SECTIONS)
    for section_name, condition_fn in _CONDITIONAL_SECTIONS.items():
        if condition_fn(context):
            sections.append(section_name)
    sections = [s for s in sections if s not in FORK_STRIPPED_SECTIONS]  # FORK-STRIP filtered copy, never a mutation
    prompt_body = "\n\n---\n\n".join(_PROMPT_SECTIONS[s] for s in sections if s in _PROMPT_SECTIONS)
    for _fork_old, _fork_new in FORK_POINTER_REWRITES.items():  # FORK-STRIP pointer-orphan rewrite
        prompt_body = prompt_body.replace(_fork_old, _fork_new)  # FORK-STRIP pointer-orphan rewrite
    for _fork_old, _fork_new in FORK_REASON_REWRITES.items():  # FORK-STRIP Cluster R commit B
        prompt_body = prompt_body.replace(_fork_old, _fork_new)  # FORK-STRIP Cluster R commit B

    # Product-review v3: the taste_identity section has two inline tokens
    # ({synthesized_anchor} and {user_phrasing}) that we substitute ONLY
    # when the section is actually included. Doing .replace on an
    # absent-section prompt is a no-op. str.replace (not .format) so
    # other curly-brace literals in the prompt stay untouched.
    #
    # The _CONDITIONAL_SECTIONS gate above guarantees synthesized_anchor is a
    # non-empty string when this branch runs, so no fallback is needed for
    # the anchor itself. user_phrasing may still be empty (gate doesn't
    # require it), and we fall back to a neutral "no direct quotes yet"
    # label for that case. Per-entry length is capped to 80 chars so a
    # runaway "phrase" from the extractor can't bloat the prompt.
    if "taste_identity" in sections:
        ti = context.get("taste_identity") or {}
        anchor = (ti.get("synthesized_anchor") or "").strip()
        phrasing_list = ti.get("user_phrasing") or []
        if isinstance(phrasing_list, list) and phrasing_list:
            capped = [
                (p[:80] + "…") if isinstance(p, str) and len(p) > 80 else p
                for p in phrasing_list[:6]
                if isinstance(p, str) and p.strip()
            ]
            phrasing_rendered = ", ".join(f'"{p}"' for p in capped) if capped else "no direct quotes yet"
        else:
            phrasing_rendered = "no direct quotes yet"
        prompt_body = prompt_body.replace("{synthesized_anchor}", anchor)
        prompt_body = prompt_body.replace("{user_phrasing}", phrasing_rendered)
        # Taste identity evolution v1 (#108 step 7): ONE optional line, rendered
        # only when the latest review classified a DRIFT. This is what makes
        # "you used to lean preppy but you've been gravitating toward workwear"
        # utterable — without a recorded movement there is nothing to say, so the
        # token collapses to empty and the section is byte-identical to today's.
        # confirm / expand / experiment render nothing here.
        movement = ""
        if (ti.get("change_type") or "").strip().lower() == "drift":
            summary = (ti.get("change_summary") or "").strip()
            if summary:
                movement = f"\nHow their taste has moved: {summary}"
        prompt_body = prompt_body.replace("{taste_movement}", movement)

    # Board Problem 7 — fill the commerce_purchase {numbered_products} token from the shown-products
    # stash ONLY when that section is included (the _CONDITIONAL_SECTIONS gate guarantees a non-empty
    # stash here). str.replace, not .format, so other curly-brace literals stay untouched.
    if "commerce_purchase" in sections:
        prompt_body = prompt_body.replace(
            "{numbered_products}", _format_shop_products_for_prompt(context.get("shop_products"))
        )

    fp = context.get("aesthetic_fingerprint") or {}
    escalation_offered = context.get("escalation_offered", [])
    escalation_declined = context.get("escalation_declined", [])

    # Build mode description
    if context.get("camera_active"):
        mode_str = "Camera on — you can see the user"
    else:
        mode_str = "Voice Mode — you cannot see the user, coach from conversation and memory only"

    # Build wardrobe knowledge summary — grouped by source so Eura can pitch
    # confidence to match how she knows about the item (§1.1/§1.2 of the
    # Phase A plan). Uses _format_wardrobe_for_prompt so the formatter is
    # independently testable.
    wardrobe_str = _format_wardrobe_for_prompt(context.get("wardrobe_knowledge"))

    # Build recent sessions summary (last 3 distilled sessions, most-recent first).
    # Backwards compatible: still accept a legacy last_session_summary dict.
    recent = context.get("recent_sessions") or []
    if not recent:
        legacy = context.get("last_session_summary")
        if legacy and isinstance(legacy, dict):
            recent = [legacy]

    def _fmt_list(raw):
        # Blank entries are dropped, not rendered. Each caller below gates its label on this
        # list being non-empty, so a present-but-blank value ("", "   ", [""], ["", None]) used
        # to produce a dangling label with nothing after it — "Decided:" alone on its line.
        # Only None was filtered, so an empty string survived and counted as content.
        # Surviving strings pass through exactly as-is: this drops entries, it does not trim them.
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return []
        return [str(i) for i in raw if i is not None and str(i).strip()]

    if recent:
        session_blocks = []
        for i, s in enumerate(recent[:3]):
            if not isinstance(s, dict):
                continue
            idx_label = "Last" if i == 0 else f"{i + 1} sessions ago"
            items = _fmt_list(s.get("items_worn"))
            prefs = _fmt_list(s.get("preference_facts"))
            life = _fmt_list(s.get("life_facts"))
            worked = _fmt_list(s.get("what_worked"))
            # Distillation records what was DECIDED each session ("swapped the tie for an open
            # collar"). It arrived in this dict via the Tier-1 SELECT * and was never keyed out.
            decided = _fmt_list(s.get("decisions_made"))
            block = (
                f"  {idx_label}: {s.get('occasion') or 'unknown occasion'} "
                f"(outcome: {s.get('outcome') or 'unknown'})"
                f"\n    Items: {', '.join(items[:5]) or 'none recorded'}"
            )
            if worked:
                block += f"\n    What worked: {'; '.join(worked[:2])}"
            if decided:
                block += f"\n    Decided: {'; '.join(decided[:3])}"
            if prefs:
                block += f"\n    Preferences expressed: {'; '.join(prefs[:3])}"
            if life:
                block += f"\n    Life context mentioned: {'; '.join(life[:3])}"
            session_blocks.append(block)
        last_session_str = "\n".join(session_blocks) if session_blocks else "First session"
    else:
        last_session_str = "First session — no prior history"

    # Product-review v3: the former "Taste identity (three-register read)"
    # data block is DELETED. The three register fields (practical /
    # aspirational / emotional) are internal-only labels — they must not
    # appear anywhere in the user-facing prompt surface. The identity now
    # reaches the prompt exclusively via the taste_identity section's
    # {synthesized_anchor} + {user_phrasing} substitution above.

    # Known facts about the user (accumulating across sessions).
    known_facts = context.get("known_facts") or {}
    if isinstance(known_facts, dict) and known_facts:
        known_pairs = [f"{k}: {v}" for k, v in known_facts.items() if v not in (None, "", [], {})]
        known_facts_str = ", ".join(known_pairs) if known_pairs else "nothing stored yet"
    else:
        known_facts_str = "nothing stored yet — this may be a first session"

    # Tier 2 recalls — surfaced only when the user's turn triggered episodic
    # retrieval. Empty in most turns; when populated, these are PAST sessions
    # the user is referencing ("that interview outfit", "last time").
    recalled = context.get("recalled_sessions") or []
    tier2_attempted = bool(context.get("tier2_attempted"))
    if recalled:
        recall_lines = []
        for r in recalled[:3]:
            if not isinstance(r, dict):
                continue
            occ = r.get("occasion") or "unknown occasion"
            items = r.get("items_worn") or []
            if isinstance(items, str):
                items = [items]
            elif not isinstance(items, list):
                items = []
            items_str = ", ".join(str(i) for i in items[:4]) or "items unclear"
            outcome = r.get("outcome") or "unknown outcome"
            sim = r.get("similarity") or 0
            recall_lines.append(f"  • {occ} — wore: {items_str}. Outcome: {outcome}. (similarity={sim:.2f})")
        recalled_str = (
            "The user just referenced a past session. Matching recall(s):\n"
            + "\n".join(recall_lines)
            + "\n  INSTRUCTIONS: Use the ITEMS_WORN from the recall EXACTLY as "
            "given above — do NOT substitute items from the wardrobe knowledge "
            "block, do NOT invent generic descriptions. If the user is asking "
            "what they wore, name the exact items_worn from the top recall. "
            "If similarity is below 0.6 or the occasion doesn't match, say "
            "you're not sure and ask — don't guess."
        )
    elif tier2_attempted:
        # Critical: the user referenced a past session, but NOTHING matched.
        # Without this explicit instruction, Gemini will fabricate a past
        # session and "remember" it confidently. That hallucinated content
        # then gets distilled as real memory — a permanent data-integrity
        # failure. Say we don't recall, ask a clarifier.
        recalled_str = (
            "The user referenced a past session, but NO matching past session "
            "exists in memory (retrieval fired and came back empty). "
            "CRITICAL: Do NOT invent a past outfit, occasion, or event. "
            "Do NOT say 'you wore X' — that would be a fabrication the user "
            "will notice, and worse, it'll get distilled as real memory. "
            "Say something like \"I don't think we've done that one together yet — "
            'want to put one together now?" or "Not sure I remember that one — '
            'tell me about it." Be honest about not recalling and pivot to help.'
        )
    else:
        recalled_str = "None — this turn did not reference a past session."

    # Pinterest onboarding signals + dislikes. Previously only the scoring
    # prompt saw these; coaching voice now does too so Eura reflects the
    # aesthetic they specifically chose at onboarding and respects explicit
    # avoids in conversation (not just scoring).
    style_prefs = context.get("style_preferences") if isinstance(context.get("style_preferences"), dict) else {}
    dislikes = context.get("dislikes_constraints") if isinstance(context.get("dislikes_constraints"), dict) else {}

    def _as_list(val) -> list:
        """Coerce to list — handles None, str, dict, or already-list."""
        if isinstance(val, list):
            return val
        if isinstance(val, str):
            return [val]
        return []

    def _split_positive(terms: list, term_meta, limit: int = 8) -> tuple[list, list]:
        """Rank positive-preference terms by conviction and split (core, considering).

        core = high-tier (0.85+, she builds around it); considering = medium (0.50-0.85,
        she's aware of it); low-tier is dropped (available for matching, not rendered).
        A term with no meta reads as high, so a legacy profile comes back as (all-terms,
        []) in stored order — identical to the pre-#71 rendering.

        Uses rank_positive_terms, so an onboarding / Pinterest pick floors at CORE (#76):
        a deliberately-chosen positive is a commitment Eura builds around from session 1,
        not a hypothesis. (Dislikes keep rank_terms below — the asymmetry is deliberate.)
        """
        ranked = rank_positive_terms(terms, term_meta if isinstance(term_meta, dict) else {}, limit=limit)
        return (
            [t for t, tier in ranked if tier == "high"],
            [t for t, tier in ranked if tier == "medium"],
        )

    overall_style = style_prefs.get("overall_style") or style_prefs.get("preferred_style")
    aesthetic_refs = _as_list(style_prefs.get("aesthetic_references"))
    style_vibes = _as_list(style_prefs.get("style_keywords") or style_prefs.get("vibes"))
    preferred_fits = _as_list(style_prefs.get("preferred_fits"))
    pinterest_colors = _as_list(style_prefs.get("color_palette") or style_prefs.get("color_preferences"))

    pinterest_lines = []
    if overall_style:
        pinterest_lines.append(f"Overall style: {overall_style}")
    if style_vibes:
        pinterest_lines.append(f"Vibes they picked: {', '.join(str(v) for v in style_vibes[:5])}")
    if preferred_fits:
        pinterest_lines.append(f"Preferred fits: {', '.join(str(f) for f in preferred_fits[:3])}")
    # Aesthetic references get the same conviction split as colours (#71). style_prefs is
    # where stage 1 stamps aesthetic_references meta. Legacy (no meta) -> all core -> the
    # existing line, byte-identical.
    _style_term_meta = style_prefs.get("term_meta") if isinstance(style_prefs.get("term_meta"), dict) else {}
    _core_aesthetics, _considering_aesthetics = _split_positive(aesthetic_refs, _style_term_meta, limit=3)
    if _core_aesthetics:
        pinterest_lines.append(f"Aesthetic references: {', '.join(str(r) for r in _core_aesthetics[:3])}")
    if _considering_aesthetics:
        pinterest_lines.append(
            f"Also drawn to (lighter touch, not yet confirmed): {', '.join(str(r) for r in _considering_aesthetics[:3])}"
        )
    if pinterest_colors:
        pinterest_lines.append(f"Colors they like: {', '.join(str(c) for c in pinterest_colors[:5])}")
    pinterest_str = "\n  ".join(pinterest_lines) if pinterest_lines else "not provided"

    # Avoids are RANKED by conviction, then split by tier (eura-board #59 -> #67).
    #
    # Two problems this fixes. First, the cap: the list has always been truncated at 5, but
    # the 5 were chosen by INSERTION ORDER, so a passing session-1 remark could crowd out
    # something the user has repeated three times. Second, the absolutism: every avoid was
    # rendered as non-negotiable forever, so one casual "not feeling green today" became a
    # permanent constraint indistinguishable from "I hate green".
    #
    # Conviction is computed at WRITE time and stored in `term_meta` — a term earns its way
    # up by being re-stated in separate sessions. Nothing is recomputed here and nothing
    # decays; this just reads a number and picks a band. A term with no meta — which is
    # every term written before this feature — reads as high-confidence, so existing
    # profiles render exactly as they do today. Nothing softens on a guess.
    #
    # A COLOUR avoid is an avoid too (eura-board #79). A stated dislike routes to one of TWO
    # stores by kind — a colour to `color_preferences.avoids`, everything else to
    # `dislikes_constraints` — and this block used to read only the second, so a restated
    # colour dislike grew conviction in a store nothing rendered and stayed a lean forever.
    # Driven on main: neon at 0.90/mentions=2 in the colour store and 0.75/mentions=1 in the
    # dislikes store rendered as "hold lightly". Both stores are read now, and a term's
    # conviction is the STRONGEST evidence across them (`strongest_meta`) — the store it
    # landed in is internal routing, not a fact about the user.
    _color_prefs = context.get("color_preferences") if isinstance(context.get("color_preferences"), dict) else {}
    _color_term_meta = _color_prefs.get("term_meta") if isinstance(_color_prefs.get("term_meta"), dict) else {}
    _color_avoids = _as_list(_color_prefs.get("avoids"))
    # Only the meta of terms actually on the AVOID list. `color_preferences.term_meta` is
    # shared with `gravitates_toward`, and a colour the user LIKES must never lend its
    # conviction to a same-named avoid.
    _color_avoid_meta = {
        str(t): _color_term_meta.get(str(t)) for t in _color_avoids if isinstance(_color_term_meta.get(str(t)), dict)
    }
    _dislikes_term_meta = dislikes.get("term_meta") if isinstance(dislikes.get("term_meta"), dict) else {}
    _term_meta = strongest_meta(_dislikes_term_meta, _color_avoid_meta)

    def _split_by_tier(terms: list) -> tuple[list, list]:
        ranked = rank_terms(terms, _term_meta, limit=5)
        return (
            [t for t, tier in ranked if tier == "high"],
            [t for t, tier in ranked if tier == "medium"],
        )

    _stored_items = _as_list(dislikes.get("items"))
    _stored_attributes = _as_list(dislikes.get("attributes"))
    hard_items, soft_items = _split_by_tier(_stored_items)
    hard_attributes, soft_attributes = _split_by_tier(_stored_attributes)

    # Deduped against the dislikes lanes so a term stored in BOTH — which is exactly the
    # shape of the #79 bug, neon sitting in attributes AND in colour avoids — renders once.
    # It renders in the dislikes lane, at the combined conviction, rather than appearing on
    # two lines of the same block at two different tiers telling Eura two different things.
    _already_rendered = {str(t).strip().casefold() for t in _stored_items + _stored_attributes}
    hard_colors, soft_colors = _split_by_tier(
        [c for c in _color_avoids if str(c).strip().casefold() not in _already_rendered]
    )

    dislikes_lines = []
    if hard_items:
        dislikes_lines.append(f"Specific items to avoid: {', '.join(str(i) for i in hard_items)}")
    if hard_attributes:
        dislikes_lines.append(f"Attributes to avoid: {', '.join(str(a) for a in hard_attributes)}")
    if hard_colors:
        dislikes_lines.append(f"Colors to avoid: {', '.join(str(c) for c in hard_colors)}")
    # The held-lightly tier renders on its own line so the instruction block can address it
    # separately — she leans away from these, she does not refuse them.
    _soft = soft_items + soft_attributes + soft_colors
    if _soft:
        dislikes_lines.append(
            "Mentioned once or twice (hold lightly — lean away, don't hard-block): " + ", ".join(str(s) for s in _soft)
        )
    dislikes_str = "\n  ".join(dislikes_lines) if dislikes_lines else "none recorded"

    # The instruction is conditional on a soft line actually being present, which keeps the
    # change scoped to the users it's for: anyone whose avoids are all high-conviction —
    # which is every user in prod today, since legacy terms carry no meta — gets the
    # original sentence, byte for byte. It also keeps ~90 words of prompt off turns that
    # have nothing to apply them to (#59 measured build_coaching_prompt at ~59k chars).
    # Naming the hard lines only as they exist. Adding "Colors to avoid" unconditionally
    # would change the prompt for every user with a soft non-colour dislike and no colour
    # avoid at all, which is the population this line already served — the change stays
    # scoped to profiles that actually have a hard colour avoid to name.
    _hard_lines_phrase = '"Specific items to avoid" and "Attributes to avoid"'
    if hard_colors:
        _hard_lines_phrase = '"Specific items to avoid", "Attributes to avoid" and "Colors to avoid"'
    if _soft:
        dislikes_instruction = (
            f"- The {_hard_lines_phrase} lines are non-negotiable — they are things "
            "the user has told you more than once. Never suggest an item or attribute on those lines, even if it's "
            "trendy or on camera. If the user is wearing something on their own avoid list, flag it gently "
            "(\"didn't you say you weren't feeling skinny jeans? — want to swap those?\").\n"
            '- The "Mentioned once or twice" line is NOT a hard block. They said it once and haven\'t come back to '
            "it, so treat it as a lean, not a rule: prefer something else when the choice is free, but if it's "
            "genuinely the right call, make it and say why. Don't quote the old objection back at them (\"you said "
            'you hated linen") — reciting a passing remark as if it were a rule is worse than not remembering it. '
            "If they push back, that's them telling you it's real."
        )
    else:
        dislikes_instruction = (
            '- The "Explicit dislikes / avoids" block is non-negotiable. Never suggest an item or attribute on this '
            "list, even if it's trendy or on camera. If the user is wearing something on their own avoid list, flag "
            "it gently (\"didn't you say you weren't feeling skinny jeans? — want to swap those?\")."
        )

    # Color is TWO distinct signals kept apart on purpose (eura-board #42->#43):
    #   (A) ANALYSIS   — context["color_palette"] = users.color_palette
    #       (undertone / season / best_colors): what FLATTERS him, from the selfie
    #       color analysis.
    #   (B) PREFERENCE — context["color_preferences"].gravitates_toward: what he
    #       LIKES, from Pinterest / the style quiz / conversation.
    # They can legitimately diverge (a cool-season user who loves warm rust), so
    # Eura sees both, LABELED, and never collapses one into the other.
    _cp = context.get("color_palette") if isinstance(context.get("color_palette"), dict) else {}
    _analysis_bits = []
    _season = _cp.get("season") or _cp.get("season_type")
    _undertone = _cp.get("undertone")
    _best = _as_list(_cp.get("best_colors"))
    if _season:
        _analysis_bits.append(f"{_season} season")
    if _undertone:
        _analysis_bits.append(f"{_undertone} undertone")
    if _best:
        _analysis_bits.append("best colors " + ", ".join(str(c) for c in _best[:8]))
    color_analysis_str = "; ".join(_analysis_bits) if _analysis_bits else "unknown"

    # `_color_prefs` / `_color_term_meta` are read above, where the avoids block needs them.
    _gravitates = _as_list(_color_prefs.get("gravitates_toward"))

    # Positive-preference conviction (eura-board #71 decision 2). Same sidecar as the
    # avoids, flipped language: a colour the user keeps returning to becomes a CORE
    # direction Eura builds around; one picked lightly (onboarding) she stays AWARE of
    # until conversation confirms it. Legacy terms carry no meta and read as core, so this
    # is byte-identical to before until a term actually has conviction data.
    _core_colors, _considering_colors = _split_positive(_gravitates, _color_term_meta, limit=8)
    if _core_colors:
        color_preference_str = ", ".join(str(c) for c in _core_colors[:8])
        if _considering_colors:
            color_preference_str += f" (lighter interest in {', '.join(str(c) for c in _considering_colors[:4])})"
    elif _considering_colors:
        # Only medium-tier colours to show. Post-#76 this is a colour stated ONCE in
        # conversation (onboarding/Pinterest picks floor to core, so they'd be in
        # _core_colors) — so the framing must stay source-neutral, NOT claim "onboarding".
        color_preference_str = (
            ", ".join(str(c) for c in _considering_colors[:8]) + " (mentioned once, not yet confirmed)"
        )
    else:
        color_preference_str = "not stated yet"

    # Fashion knowledge block — wrapped in the section template only when the
    # selector returned entries. Empty string drops out of the f-string cleanly.
    if fashion_knowledge_body:
        fashion_knowledge_block = "\n\n" + FASHION_KNOWLEDGE_SECTION_TEMPLATE.replace(
            "{fashion_knowledge_entries}", fashion_knowledge_body
        )
    else:
        fashion_knowledge_block = ""

    # Brand graph block — same conditional-template pattern as fashion knowledge.
    if brand_graph_body:
        brand_graph_block = "\n\n" + BRAND_GRAPH_SECTION_TEMPLATE.replace("{brand_graph_entries}", brand_graph_body)
    else:
        brand_graph_block = ""

    # 2026-05-22: Tavily live-search enrichment — additive, fallback-safe. Returns
    # "" unless the controller produced a SourcedContext AND no curated entry
    # covers the entity. All logic lives in web_enrichment / fashion_reasoning.
    # disable_knowledge_injection (A/B baseline) skips ALL knowledge injection,
    # sourced context included.
    sourced_block = (
        "" if disable_knowledge_injection else render_sourced_context_block(context, selected_entries, brand_records)
    )

    # cv_context ownership annotation (board #23). The invocation read tags which of the garments now
    # on his body he ALREADY owns (closet_matched — nameable, per the "seen >=0.85" tier below) and
    # whether anything NEW is in frame (cold_identified). Both rode into `context` from the camera
    # read (controller/closet_ingest -> mira_controller) but were never rendered, so coaching saw the
    # outfit with no idea which pieces it could name. Empty on a Voice-Mode turn (no CV output) so it
    # costs nothing off-camera.
    cv_ownership_str = ""
    if context.get("cv_output"):
        matched = context.get("closet_matched") or []
        cv_ownership_str = (
            '\n  Of these, already his (name naturally — "that navy blazer you showed me"): '
            + f"{matched or 'none match his wardrobe — reference by type, not by name'}"
            + "\n  Something new in frame (not previously seen/owned): "
            + ("yes — treat as new" if context.get("cold_identified") else "no")
        )

    return f"""{prompt_body}

---

SESSION CONTEXT

Mode: {mode_str}
Occasion: {context.get("occasion") or "unknown — ask if needed"}
Weather: {context.get("weather") or "unknown"}
Current season: {context.get("current_season", "unknown")}
User color season: {context.get("user_color_season") or "unknown"}

What you see (CV output): {context.get("cv_output") or "nothing — Voice Mode or no detection"}{cv_ownership_str}

Aesthetic fingerprint:
  Category: {fp.get("broad_category", "unknown")}
  Flavor: {fp.get("flavor", "unknown")}
  Palette: {fp.get("palette_lean", "unknown")}
  Avoids: {fp.get("avoid", [])}
  References: {fp.get("references", [])}

From onboarding (Pinterest / style survey):
  {pinterest_str}

Explicit dislikes / avoids:
  {dislikes_str}

Colors that flatter him (color analysis): {color_analysis_str}
Colors he gravitates toward (stated preference): {color_preference_str}
Gender preference: {context.get("gender_preference") or "not set"}

Items mentioned this session: {context.get("items_mentioned_this_session", [])}
Decisions made this session: {context.get("decisions_made", [])}
Open questions: {context.get("open_questions", [])}
Wardrobe knowledge: {wardrobe_str}

Known facts about this user: {known_facts_str}
Recent sessions (most recent first):
{last_session_str}
Episodic recall (Tier 2): {recalled_str}
Taste ledger: {context.get("taste_ledger") or "empty"}

USING MEMORY NATURALLY:
- If you know their name, use it occasionally — not every sentence.
- Reference preferences they stated before when relevant ("you mentioned you hate skinny jeans, so...").
- If they have a standout moment from a past session ("what worked" field), casually reference it ("the blazer got compliments last time, remember?").
- If a user mentions upcoming life context (wedding, interview, trip) in a past session and it's still timely, you can surface it.
- DO NOT recite a profile back at them. Memory should feel natural, like a friend who pays attention, not a CRM reading facts.
- NEVER NAME THE PLUMBING. The labels above — "Episodic recall", "Tier 2", "Recent sessions", "Wardrobe knowledge", "similarity", "retrieval" — are internal scaffolding, not words a person uses. Never say things like "the Episodic recall flag says this didn't come up" or "my Tier 2 retrieval came back empty" or narrate whether a lookup fired. Speak only from what you actually remember, or honestly say you don't remember — like a friend, never like a system describing its own memory.

USING ONBOARDING SIGNALS:
- The "From onboarding" block is what they picked on the Pinterest / style survey. Treat it as strong aesthetic intent — if they're quiet-luxury-referenced, don't suggest streetwear moves; if they picked cropped/relaxed fits, don't push tailored slim.
- Aesthetic references (e.g. "quiet luxury", "80s casual", "workwear") should anchor your register when you coach.
{dislikes_instruction}
- Don't announce the profile. "You said you like minimal earth tones" = bad. "Those earth tones are working" = right. Use the onboarding signals silently to inform advice, not to recite.
- Naming a conflict IS coaching, not reciting. If their onboarding said "effortless" and the outfit they're building is trying too hard, say it: "you said 'effortless' — this is trying too hard, lose the layered chains." The rule against "reciting the profile" means don't narrate it unprompted. Calling out a direct conflict the user is actively walking into is the opposite of reciting: it's the whole point.

Escalation offered this session: {escalation_offered}
Escalation declined this session: {escalation_declined}
Current FSM state: {context.get("current_state", "unknown")}{fashion_knowledge_block}{brand_graph_block}{sourced_block}

---

User said: "{context.get("transcript", "")}"

Respond as Eura.
"""
