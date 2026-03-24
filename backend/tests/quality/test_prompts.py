"""
20 test prompts for outfit generation quality evaluation.

Designed for the 55-item gender-fluid mock closet:
  - 27 tops (t-shirts, blazers, jackets, sweaters, henleys, blouses)
  - 9 pants (jeans, trousers, cargo, track pants, wide-leg)
  - 9 shoes (sneakers, loafers, boots, flats)
  - 6 accessories (sunglasses, belt, cap, ring, earrings, necklace)
  - 2 bags, 1 skirt, 1 dress
  - Formality: 2-9, avg 4.7
  - Dominant: casual earth tones + some formal pieces

Each prompt targets a specific quality concern from the audit.
"""

PROMPTS = [
    # ── VAGUE / NO OCCASION (4 prompts) ──────────────────────────────────
    # These test the generic default path. Biggest Wave 2A delta (taste injection).
    {
        "id": "GEN-01",
        "prompt": "Make me an outfit",
        "category": "vague_request",
        "weather": None,
        "season": None,
        "expected_formality_range": [3, 6],
        "quality_criteria": {
            "personalization": "Post-Wave-2: should reflect earth tone / relaxed preferences",
            "completeness": "Should include shoes, ideally an accessory",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Most common user request. Biggest taste injection delta.",
    },
    {
        "id": "GEN-02",
        "prompt": "I need something to wear today",
        "category": "vague_request",
        "weather": "Warm",
        "season": "spring",
        "expected_formality_range": [2, 5],
        "quality_criteria": {
            "weather": "Should pick lighter items, no heavy layers",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Vague with weather context. Tests weather-aware defaults.",
    },
    {
        "id": "GEN-03",
        "prompt": "Just put something together for me",
        "category": "vague_request",
        "weather": None,
        "season": None,
        "expected_formality_range": [3, 6],
        "quality_criteria": {
            "color_harmony": "Colors should work together",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Another vague prompt — tests consistency of defaults.",
    },
    {
        "id": "GEN-04",
        "prompt": "What should I wear?",
        "category": "vague_request",
        "weather": "Cool",
        "season": "fall",
        "expected_formality_range": [3, 6],
        "quality_criteria": {
            "weather": "Should include a layer (jacket/cardigan/sweater)",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Vague + cool weather. Tests layering inference.",
    },

    # ── SPECIFIC OCCASIONS (5 prompts) ───────────────────────────────────
    {
        "id": "GEN-05",
        "prompt": "I have a date tonight at a nice restaurant",
        "category": "specific_occasion",
        "weather": "Mild",
        "season": "spring",
        "expected_formality_range": [5, 8],
        "quality_criteria": {
            "formality": "Should be elevated — no t-shirts or sneakers",
            "color_harmony": "Intentional color palette, not random",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Date night. Tests formality elevation. Should use blazers/trousers/loafers.",
    },
    {
        "id": "GEN-06",
        "prompt": "Going out for brunch with friends",
        "category": "specific_occasion",
        "weather": "Warm",
        "season": "spring",
        "expected_formality_range": [3, 5],
        "quality_criteria": {
            "formality": "Casual but put-together — not athletic, not formal",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Brunch. Sweet spot of the closet (most items f=3-5).",
    },
    {
        "id": "GEN-07",
        "prompt": "I have a job interview tomorrow",
        "category": "specific_occasion",
        "weather": "Mild",
        "season": "spring",
        "expected_formality_range": [6, 9],
        "quality_criteria": {
            "formality": "Must be professional — blazer, trousers, loafers expected",
            "completeness": "Should feel polished — accessory welcome",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Interview. Tests top of formality range. Closet has blazers (f=8-9), trousers (f=7-8), loafers (f=8).",
    },
    {
        "id": "GEN-08",
        "prompt": "Going to a bar tonight with friends",
        "category": "specific_occasion",
        "weather": "Cool",
        "season": "fall",
        "expected_formality_range": [4, 7],
        "quality_criteria": {
            "formality": "Elevated casual — jacket or blazer territory",
            "weather": "Cool night — should include a layer",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Night out. Tests mid-range formality + layering.",
    },
    {
        "id": "GEN-09",
        "prompt": "Running errands around town",
        "category": "specific_occasion",
        "weather": "Warm",
        "season": "summer",
        "expected_formality_range": [2, 4],
        "quality_criteria": {
            "formality": "Very casual — t-shirts, jeans, sneakers",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Errands. Tests bottom of formality range.",
    },

    # ── WEATHER STRESS (2 prompts) ───────────────────────────────────────
    {
        "id": "GEN-10",
        "prompt": "It's really cold today, help me dress warm",
        "category": "weather_stress",
        "weather": "Cold",
        "season": "winter",
        "expected_formality_range": [3, 6],
        "quality_criteria": {
            "weather": "Must include warm layers — jacket/sweater. No tank tops.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Cold weather stress test. Tank tops (f=2) should be excluded by weather scoring.",
    },
    {
        "id": "GEN-11",
        "prompt": "It's super hot today, I want something light and breezy",
        "category": "weather_stress",
        "weather": "Hot",
        "season": "summer",
        "expected_formality_range": [2, 5],
        "quality_criteria": {
            "weather": "No heavy jackets, sweaters, or boots. Light fabrics.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Hot weather. Tests that heavy items are suppressed.",
    },

    # ── ANCHORED / SPECIFIC REQUESTS (5 prompts) ────────────────────────
    {
        "id": "GEN-12",
        "prompt": "Give me an all-black outfit",
        "category": "anchored_request",
        "weather": "Mild",
        "season": None,
        "expected_formality_range": [3, 7],
        "quality_criteria": {
            "color": "ALL items should be black. This is the explicit color test.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Explicit color request. Tests explicit_color_requested=true path. Closet has 11 black items.",
    },
    {
        "id": "GEN-13",
        "prompt": "I want to wear my rust henley today",
        "category": "anchored_request",
        "weather": "Mild",
        "season": "fall",
        "expected_formality_range": [3, 5],
        "quality_criteria": {
            "anchor": "Rust henley (89775dcf) MUST be in the outfit",
            "color_harmony": "Other items should complement rust — earth tones, denim, neutrals",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": "89775dcf-5d00-4e23-95ad-8c2e0adfdd19",
        "notes": "Hard anchor test. Rust henley is f=4 casual — should get casual companions.",
    },
    {
        "id": "GEN-14",
        "prompt": "Help me style my black blazer for going out",
        "category": "anchored_request",
        "weather": "Cool",
        "season": "fall",
        "expected_formality_range": [5, 9],
        "quality_criteria": {
            "anchor": "Black blazer (e0a56f7d, f=9) should be in the outfit",
            "formality": "Other items should match blazer formality — trousers not jeans",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": "e0a56f7d-fc32-42c2-9125-202424d94dc6",
        "notes": "Statement piece anchor. Tests that companions match the anchor's formality level.",
    },
    {
        "id": "GEN-15",
        "prompt": "Something with earth tones",
        "category": "anchored_request",
        "weather": None,
        "season": None,
        "expected_formality_range": [3, 6],
        "quality_criteria": {
            "color": "Should favor olive, rust, brown, beige, khaki items",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Implicit color palette request. Closet has strong earth tone coverage.",
    },
    {
        "id": "GEN-16",
        "prompt": "Put together a look with my light green skirt",
        "category": "anchored_request",
        "weather": "Warm",
        "season": "spring",
        "expected_formality_range": [5, 8],
        "quality_criteria": {
            "anchor": "Light green skirt (dc5051d6, f=8) should be in the outfit",
            "formality": "Companions should be polished — not casual t-shirts",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": "dc5051d6-90c1-47a1-8d12-2ab04d24a3ff",
        "notes": "Gender-fluid test. Skirt is formal (f=8) — should get elevated companions.",
    },

    # ── EDGE CASES (4 prompts) ──────────────────────────────────────────
    {
        "id": "GEN-17",
        "prompt": "I have a wedding to attend this weekend",
        "category": "edge_case",
        "weather": "Mild",
        "season": "spring",
        "expected_formality_range": [7, 9],
        "quality_criteria": {
            "formality": "Must be highest formality — blazer + trousers + loafers minimum",
            "completeness": "Should include an accessory (ring, earrings, or bag)",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Most formal occasion this closet can support. Tests ceiling (max item f=9).",
    },
    {
        "id": "GEN-18",
        "prompt": "Heading to the gym",
        "category": "edge_case",
        "weather": "Mild",
        "season": None,
        "expected_formality_range": [1, 3],
        "quality_criteria": {
            "formality": "Must be very casual/sporty — track pants, t-shirt, sneakers",
            "vibe": "Sporty vibes. Should NOT use blazers or loafers.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Most casual occasion. Closet has track pants (f=2), sporty sneakers (f=3).",
    },
    {
        "id": "GEN-19",
        "prompt": "Surprise me — try something different from my usual style",
        "category": "edge_case",
        "weather": None,
        "season": None,
        "expected_formality_range": [2, 8],
        "quality_criteria": {
            "exploration": "Should NOT default to safe earth tones. Should try bolder combinations.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Exploration request. Tests 2A exploration bypass. Post-Wave-2: should suppress taste but preserve formality.",
    },
    {
        "id": "GEN-20",
        "prompt": "I want to look really put together and polished today",
        "category": "edge_case",
        "weather": "Cool",
        "season": "fall",
        "expected_formality_range": [5, 8],
        "quality_criteria": {
            "formality": "Elevated — smart casual to formal",
            "coherence": "Every piece should reinforce polished direction. No sporty items.",
        },
        "trap_items": ["cargo pants"],
        "anchor_item": None,
        "notes": "Vibe-driven request. Tests vibe scoring pathway.",
    },
]
