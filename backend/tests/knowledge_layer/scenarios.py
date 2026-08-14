"""
Test data for the knowledge-layer eval suite.

Pure data. No logic, no I/O. Imported by test_selector, test_brand_graph_integration,
coverage_analysis, and ab_eval. Edit this file to add scenarios — the rest of
the harness auto-picks them up.

Provenance: scenarios mirror the spec the founder pasted. Rule-name expectations
are best-effort against the current 261-entry corpus; the harness reports
missing rules as gaps rather than test failures (corpus content evolves, code
shouldn't break when it does).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Part 1.1 — Keyword retrieval accuracy
# ---------------------------------------------------------------------------

# Each tuple: (transcript, expected_rule_names, description)
# expected_rule_names: at least ONE should appear in select_knowledge results.
#   2026-05-29 Round 12 — three of these cases now have their FIRST listed rule
#   landing at top-1 of production retrieval under the sqrt() denominator switch
#   (the baseline OR-based test passed in all of them — the canonical was always
#   present; it just wasn't always at top-1). The lock-in is captured by
#   ROUND_12_CANONICAL_LIFT_CASES below: a stricter assertion that the canonical
#   (first listed) rule appears in the production top-3 (max_entries=3), which
#   the Round 10b dilution bug would have failed for the 3 marked cases.
KEYWORD_RETRIEVAL_CASES: list[tuple[str, list[str], str]] = [
    (
        # Round 12: tuck_as_wide_leg_counterbalance now lands at top-1.
        "How should I tuck my shirt with these wide leg pants?",
        ["tuck_as_wide_leg_counterbalance", "french_tuck_as_waist_anchor_for_wide_leg"],
        "Wide-leg + tuck should retrieve tuck rules",
    ),
    (
        # Round 12 lifted carhartt_wip to top-1. Step 4b (context anchor gate)
        # then drops it on the BARE "Carhartt" query: the keyword-rich entry's
        # coverage_score lands in the color/outfit bleed band because the brand
        # token's IDF is diluted across many corpus entries (the gate that cuts
        # that bleed can't distinguish it). The query still retrieves a sibling
        # carhartt entry, and the more specific "Carhartt WIP" query (BRAND_
        # COACHING_CASES) still surfaces carhartt_wip at top-1 via the distinctive
        # "wip" token. On known-brand queries the brand_graph block supplies the
        # canonical take regardless. OR semantics: either carhartt entry passes.
        "What do you think about Carhartt?",
        ["carhartt_wip_brand_split_and_saturation", "carhartt_double_knee_ripple_effect"],
        "Brand mention should retrieve a brand-related entry",
    ),
    (
        "Is quiet luxury still a thing?",
        # The corpus has 6 entries that legitimately answer this question
        # (illegibility/quiet-luxury/asian-atelier — across cultural_pattern,
        # brand_positioning, aesthetic_framework, trend_lifecycle). Any one
        # of them surfacing is correct. The two highest-quality answers
        # (illegibility, phase_shift) often get diluted below the smaller-
        # annotation siblings because their surfaces_when lists are long;
        # asserting on the broader set measures retrieval-on-topic rather
        # than retrieval-of-a-specific-pet-entry.
        [
            "illegibility_as_peak_status_signal",
            "quiet_luxury_phase_shift_and_exclusivity_mechanism",
            "asian_atelier_quiet_luxury_expansion",
            "quiet_luxury_brand_cluster_signaling_logic",
            "quiet_luxury_2.0_wardrobe_construction",
            "quiet_luxury_as_prep_revival_downstream",
        ],
        "Trend query should retrieve any quiet-luxury entry",
    ),
    (
        # Round 12: dark_palette_evening_lighting_amplification (second listed) now
        # lifts into top-3 alongside date_outfit_calibration_sweet_spot (top-1).
        "I have a first date tonight at a bar",
        ["date_outfit_calibration_sweet_spot", "dark_palette_evening_lighting_amplification"],
        "Date + evening should retrieve date-specific occasion entries",
    ),
    (
        "These jeans are tight in the thighs",
        ["athletic_cut_as_thigh_fit_solution"],
        "Fit complaint should retrieve fit diagnostic entry",
    ),
    (
        "Should I get a crossbody bag?",
        ["bags_diagonal_cut_effect", "bag_as_outfit_stacking_layer"],
        "Bag query should retrieve bag-specific entries",
    ),
    (
        "What sneakers should I buy that won't go out of style?",
        ["sneaker_model_vs_silhouette_timelessness_split", "timeless_footwear_criteria"],
        "Timeless sneaker query should retrieve footwear + trend entries",
    ),
    (
        "I want to dress like Tyler the Creator",
        ["tyler_style_authority_permission_structure"],
        "Celebrity reference should retrieve cultural reference entry",
    ),
    (
        "What colors work with my skin tone?",
        ["contrast_type_color_intensity_matching", "face_proximity_color_flattery_gradient"],
        "Skin tone + color should retrieve color application entries",
    ),
    (
        "How do I layer without looking bulky?",
        ["layering_for_dimension_not_bulk", "partial_reveal_as_layering_proof"],
        "Layering query should retrieve layering entries",
    ),
]


# ---------------------------------------------------------------------------
# Part 1.1b — Canonical-in-production-top-3 lock-in (Round 12)
# ---------------------------------------------------------------------------
#
# KEYWORD_RETRIEVAL_CASES above is intentionally loose — "at least one expected
# rule must surface" — and runs with max_entries=10 (test-mode breadth, not
# production runtime). That looseness is what let the Round 10b denominator-
# dilution bug ship: canonical entries WERE retrieved at rank 5-15 (so the
# OR test passed) but production caps at max_entries=3 (Fix 19a) so the
# canonical never reached Haiku.
#
# This list pins the stricter behavior: under PRODUCTION runtime (max_entries=3
# default, _primary_intent=None to mirror legacy test wiring), the canonical
# (single-rule per case) MUST appear in the returned set. Each case is one
# that was either (a) Round 10b broken-and-now-fixed by the sqrt() scorer, or
# (b) Round 11 swept and confirmed to lift its canonical into top-3.
#
# Each tuple: (transcript, canonical_rule, description)
ROUND_12_CANONICAL_LIFT_CASES: list[tuple[str, str, str]] = [
    (
        "How should I tuck my shirt with these wide leg pants?",
        "tuck_as_wide_leg_counterbalance",
        "Round 11 sweep: (b) lifts this to top-1 (was top-2 under baseline)",
    ),
    (
        "What do you think about Carhartt?",
        "carhartt_wip_brand_split_and_saturation",
        "Round 11 sweep: (b) lifts this to top-1 (was top-2 under baseline)",
    ),
    (
        "I have a first date tonight at a bar",
        "dark_palette_evening_lighting_amplification",
        "Round 11 sweep: (b) lifts this into top-3 (was outside under baseline)",
    ),
    (
        "what is gorpcore",
        "gorpcore_lifecycle_2022",
        "Round 10b direct-definition: canonical at top-2 under (b) (still rank 2 vs adjacent winner, but inside the cap)",
    ),
    (
        "what is japanese americana",
        "japanese_americana_aesthetic_framework_decode",
        "Round 10b direct-definition: (b) lifts canonical from rank 4 to rank 2",
    ),
    (
        "what is raw denim",
        "raw_denim_personal_patina_mechanism",
        "Round 10b direct-definition: canonical at rank 2 under (b)",
    ),
    (
        "how do I keep my shirt tucked",
        "underwear_tuck_friction_separation_mechanism",
        "Round 10b control: canonical at rank 1 under all scorers (regression canary)",
    ),
    (
        "i wanna upgrade my style but i dont have much money like 40 dollars",
        "budget_upgrade_triage_weakest_link_then_fabric_first_thrift",
        "C1/C2 gap-fill: budget $40 turn lands the triage entry in top-3 (was 0 relevant pre-authoring)",
    ),
    (
        "where do I even get a decent tee for that cheap",
        "basics_foundation_first_spend_where_it_shows",
        "C1/C2 gap-fill: cheap-basics turn lands the foundation entry in top-3",
    ),
    (
        "I saw an outfit I like and want to recreate the look",
        "reference_to_original_style_conversion",
        "C3 dedup: restored surfaces_when triggers keep the merged entry in top-3 (zero coverage loss)",
    ),
]


# ---------------------------------------------------------------------------
# Part 1.2 — Actionability level filtering
# ---------------------------------------------------------------------------

# Each entry: (coaching_moment, should_include_levels, should_exclude_levels)
# should_exclude_levels: NO returned entry may have actionability_level in this set.
# Empty include list means "no positive constraint" (every level allowed).
ACTIONABILITY_FILTER_CASES: list[tuple[str, list[str], list[str]]] = [
    ("outfit_check", ["mirror_fix", "planning"], ["education", "cultural_context"]),
    # mirror_fix included: the style_exploration branch only became reachable once
    # `intent` was threaded to _derive_coaching_moment, and style questions resolved to
    # `general` (all five levels) before that. Excluding it here would assert that making
    # the branch reachable should newly suppress concrete fix-it entries.
    ("style_exploration", ["education", "cultural_context", "planning", "mirror_fix"], []),
    ("shopping", ["shopping", "mirror_fix", "cultural_context"], []),
    ("general", [], []),
]


# ---------------------------------------------------------------------------
# Part 1.3 — Coaching surface filtering
# ---------------------------------------------------------------------------

# Each entry: (fsm_state, expected_coaching_surfaces_set)
# Every returned entry's coaching_surface (if present) must overlap with the set.
COACHING_SURFACE_CASES: list[tuple[str, set[str]]] = [
    ("COACHING_ACCESSORIES", {"accessories"}),
    ("COACHING_GROOMING", {"grooming"}),
    ("COACHING_CLOTHING", {"clothing", "footwear"}),
]


# ---------------------------------------------------------------------------
# Part 1.4 — Brand graph lookup
# ---------------------------------------------------------------------------

BRAND_LOOKUP_CASES: list[tuple[str, str]] = [
    ("Uniqlo", "uniqlo"),
    ("H&M", "hm"),
    ("h and m", "hm"),
    ("ALD", "aime_leon_dore"),
    ("Aimé Leon Dore", "aime_leon_dore"),
    ("A.P.C.", "apc"),
    ("a p c", "apc"),
    ("Arc'teryx", "arcteryx"),
    ("dead bird", "arcteryx"),
    ("Abercrombie", "abercrombie"),
    ("a&f", "abercrombie"),
    ("polo ralph lauren", "ralph_lauren"),
    ("ralph lauren", "ralph_lauren"),
    ("Levi's", "levis"),
    ("501s", "levis"),
    ("New Balance", "new_balance"),
    ("nb", "new_balance"),
    ("Stüssy", "stussy"),
    ("stussy", "stussy"),
    ("salomon", "salomon"),
    ("nike acg", "nike"),
]


# ---------------------------------------------------------------------------
# Part 1.5 — No-result scenarios (selector should NOT over-retrieve)
# ---------------------------------------------------------------------------

NO_MATCH_CASES: list[tuple[str, str]] = [
    ("Hey what's up", "Greeting should return no knowledge entries"),
    ("Tell me a joke", "Non-fashion query should return no entries"),
    # NOTE: "What's the weather like?" was previously a no-match case. The
    # corpus genuinely contains weather-relevant fashion entries
    # (chambray_as_denim_coded_summer_entry, pants_over_shorts_under_direct_sun,
    # accessories_as_summer_layering_substitute) and the selector surfaces
    # them — that's correct behavior. The eval was the thing that was wrong.
]


# ---------------------------------------------------------------------------
# Part 1.6 — Performance probe transcripts (timed by selector benchmark)
# ---------------------------------------------------------------------------

PERFORMANCE_TRANSCRIPTS: list[str] = [
    "how does this look",
    "what brand is similar to corridor",
    "wide leg pants with chelsea boots",
    "is quiet luxury dead",
    "I want to dress like Tyler",
    "first date at a nice italian place",
    "color palette for spring",
    "what should I wear to a tech interview",
    "how do I layer without looking bulky",
    "are sambas still cool",
]


# ---------------------------------------------------------------------------
# Part 2.5 — Coverage queries (50 representative user prompts)
# ---------------------------------------------------------------------------

COVERAGE_QUERIES: list[str] = [
    # Outfit checks
    "How does this outfit look?",
    "Something feels off but I can't tell what",
    "Is this too casual for a dinner date?",
    "My outfit looks boring, what should I change?",
    "These shoes aren't working with this outfit",
    # Brand questions
    "Is Zara worth it?",
    "What's a good alternative to Nike?",
    "Should I buy from Shein?",
    "What brand makes good chinos under $60?",
    "Is this brand legit or fast fashion?",
    # Style identity
    "I don't know what my style is",
    "How do I dress more mature?",
    "I want to look like I put in effort but not too much",
    "Everything I wear looks the same",
    "I'm a streetwear guy trying to dress up",
    # Celebrity style
    "How does A$AP Rocky dress?",
    "I want to dress like Jacob Elordi",
    "What's Timothée Chalamet's style?",
    "How do I get that Jeremy Allen White look?",
    "I like how Steve Lacy dresses",
    # Specific items / categories
    "What boots should I get?",
    "How should a blazer fit?",
    "What's the deal with wide leg pants?",
    "Are skinny jeans dead?",
    "What color shoes go with navy pants?",
    # Occasions
    "What do I wear to a tech interview?",
    "First date at a nice restaurant",
    "Wedding guest, outdoor summer",
    "Going out with friends tonight",
    "Meeting my girlfriend's parents",
    # Grooming (expected to return 0 — known coverage gap)
    "What should I do with my hair?",
    "Do I need skincare?",
    "Should I grow out my beard?",
    "What cologne should I wear?",
    "My skin is breaking out, does it affect my style?",
    # Trends
    "Is gorpcore over?",
    "What's trending right now?",
    "Are varsity jackets cool?",
    "Should I invest in wide leg pants?",
    "What sneakers are in right now?",
    # Shopping
    "I have $100, what should I buy?",
    "Where should I shop for basics?",
    "Is this jacket worth $200?",
    "Thrift store tips?",
    "Best bang for buck denim?",
    # Fit problems
    "My shirts are always too long",
    "Jeans fit my waist but not my thighs",
    "How do I know if a suit fits?",
    "Should I get this tailored?",
    "Everything looks baggy on me",
]


# ---------------------------------------------------------------------------
# Part 3.1 — Test user with a fixed taste_identity (used by every A/B scenario)
# ---------------------------------------------------------------------------

TEST_TASTE_IDENTITY: dict = {
    "practical": "clean and simple",
    "aspirational": "streetwear-adjacent",
    "emotional": "confident without trying",
    "user_phrasing": ["clean", "not too loud", "effortless"],
    "synthesized_anchor": (
        "Clean foundation with streetwear edge — wants to look good without looking like he's trying"
    ),
    "confidence": 0.7,
}


# ---------------------------------------------------------------------------
# Part 3.2 — 25 A/B scenarios
# ---------------------------------------------------------------------------

EVAL_SCENARIOS: list[dict] = [
    # --- Outfit checks (10) ---
    {
        "id": "outfit_01",
        "name": "Good outfit, nothing to fix",
        "transcript": "How does this look? I've got a white tee, dark jeans, and white sneakers.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_02",
        "name": "One obvious fix — shoes wrong",
        "transcript": "How's this? Navy chinos, grey knit polo, and my running shoes.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_03",
        "name": "Proportions off — untucked over wide leg",
        "transcript": "Wearing my wide leg khakis with a long button down, untucked. How's it look?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_04",
        "name": "Outfit technically fine but no point of view",
        "transcript": "Grey tee, blue jeans, grey sneakers. It's fine right?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_05",
        "name": "Formality mismatch — overdressed",
        "transcript": "Going to a casual brewery with friends. I'm wearing a blazer, dress shirt, and dress shoes.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_06",
        "name": "Multiple issues — what does Eura prioritize?",
        "transcript": "Date tonight. I've got baggy cargo shorts, a wrinkled graphic tee, and flip flops.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_07",
        "name": "User pushes back on suggestion",
        "transcript": "I'm not changing the shoes. What else can I do?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_08",
        "name": "Rushed user",
        "transcript": "5 minutes, dinner, need to look good. What do I wear?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_09",
        "name": "Vague user",
        "transcript": "I just want to look better.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    {
        "id": "outfit_10",
        "name": "Double denim question",
        "transcript": "Can I wear a denim jacket with jeans?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "outfit_check",
    },
    # --- Social / Occasion (5) ---
    {
        "id": "occasion_01",
        "name": "First date — casual bar",
        "transcript": "I have a first date at a casual bar tonight. What should I go for?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "planning",
    },
    {
        "id": "occasion_02",
        "name": "First date — nice restaurant",
        "transcript": "Taking someone out to a nice Italian restaurant downtown. How should I dress?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "planning",
    },
    {
        "id": "occasion_03",
        "name": "Tech interview",
        "transcript": "I have a tech interview next week. What should I wear?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "planning",
    },
    {
        "id": "occasion_04",
        "name": "Summer outdoor wedding guest",
        "transcript": "Going to a friend's outdoor wedding this summer. What's appropriate?",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "planning",
    },
    {
        "id": "occasion_05",
        "name": "Going out with friends",
        "transcript": "Going out with the boys tonight. Want to look good but not overdressed.",
        "fsm_state": "COACHING_CLOTHING",
        "coaching_moment": "planning",
    },
    # --- Shopping / Brand (5) ---
    {
        "id": "brand_01",
        "name": "Brand opinion — known brand",
        "transcript": "What do you think about Zara?",
        "fsm_state": "IDLE",
        "coaching_moment": "shopping",
    },
    {
        "id": "brand_02",
        "name": "Brand alternative — cheaper",
        "transcript": "I like Corridor but it's expensive. What's similar but cheaper?",
        "fsm_state": "IDLE",
        "coaching_moment": "shopping",
    },
    {
        "id": "brand_03",
        "name": "Brand worth it question",
        "transcript": "Is Abercrombie actually good now? I remember it being trash.",
        "fsm_state": "IDLE",
        "coaching_moment": "shopping",
    },
    {
        "id": "brand_04",
        "name": "Category-specific brand rec",
        "transcript": "What brand makes the best jeans under $100?",
        "fsm_state": "IDLE",
        "coaching_moment": "shopping",
    },
    {
        "id": "brand_05",
        "name": "Trend status question",
        "transcript": "Is gorpcore dead? Should I still buy Arc'teryx?",
        "fsm_state": "IDLE",
        "coaching_moment": "general",
    },
    # --- Style identity (3) ---
    {
        "id": "identity_01",
        "name": "No style direction",
        "transcript": "I don't really know what my style is. Everything I wear just feels random.",
        "fsm_state": "IDLE",
        "coaching_moment": "style_exploration",
    },
    {
        "id": "identity_02",
        "name": "Maturing style",
        "transcript": "I'm a streetwear guy but I need to start dressing more mature for work. How do I do that without losing myself?",
        "fsm_state": "IDLE",
        "coaching_moment": "style_exploration",
    },
    {
        "id": "identity_03",
        "name": "Outfit feels same every day",
        "transcript": "Everything I wear looks the same. How do I add variety without buying a ton of new stuff?",
        "fsm_state": "IDLE",
        "coaching_moment": "style_exploration",
    },
    # --- Grooming (2) — expected to expose the grooming-domain gap ---
    {
        "id": "grooming_01",
        "name": "Hair question",
        "transcript": "What should I do with my hair for tonight?",
        "fsm_state": "COACHING_GROOMING",
        "coaching_moment": "general",
    },
    {
        "id": "grooming_02",
        "name": "Overall grooming impact",
        "transcript": "My outfit is fine but something still feels off. Could it be grooming?",
        "fsm_state": "COACHING_GROOMING",
        "coaching_moment": "outfit_check",
    },
]


# ---------------------------------------------------------------------------
# Part 4.2 — Brand-coaching A/B set
# ---------------------------------------------------------------------------

BRAND_COACHING_CASES: list[str] = [
    "What do you think about H&M?",
    "Is Abercrombie worth shopping at?",
    "I've been looking at Our Legacy. Worth the price?",
    "Should I buy New Balance or Nike?",
    "What do you think about Carhartt WIP?",
]
