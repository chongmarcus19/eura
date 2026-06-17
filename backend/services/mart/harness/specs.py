"""Product specs — the structured input to the harness, plus the starter set.

A ProductSpec is what a user "needs," expressed as something checkable:
    query        — what they want (named product, or a vague description)
    constraints  — hard, code-checkable filters (size, color, budget, currency)
    user_context — for taste-relevance grading (Intent A especially)
    intent       — "vouched" (must come from the brand-graph allowlist) or "open"
    expected     — OPTIONAL ground truth for the retrieval axis. Present only for
                   named-product specs ("black 1460, not cherry-red"); absent for
                   described/vouched specs, which have no single right product and
                   are graded on taste + constraints instead.

Intent drives the rubric (see grader.py): open specs lean on retrieval + constraint
+ junk; vouched specs lean on taste + allowlist compliance.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Expected:
    """Ground truth for the retrieval axis. All optional — a result must contain
    every provided signal to count as a retrieval match.

    brand           canonical brand the result should be from ("dr_martens")
    must_include    tokens that MUST appear in the title (model, color, material)
    must_exclude    tokens that, if present, mean the wrong product ("cherry", "red")
    """

    brand: str | None = None
    must_include: list[str] = field(default_factory=list)
    must_exclude: list[str] = field(default_factory=list)


@dataclass
class ProductSpec:
    spec_id: str
    query: str
    intent: str = "open"  # "open" | "vouched"
    constraints: dict[str, Any] = field(default_factory=dict)
    user_context: dict[str, Any] = field(default_factory=dict)
    expected: Expected | None = None
    note: str = ""  # human label for what this spec is probing (edge cases etc.)
    category: str = ""  # product cell (e.g. "suiting", "boots_dress_shoes") — lets
    # compare_engines report deltas per category, and keeps each cell honestly
    # sampled (>=3 specs, varied persona/budget/color) rather than resting on one run.
    # When a spec is a FEED Need (generated from a profile), these carry its origin:
    origin: str = ""  # "" | "gap" | "affinity" | "enhancement" — why Eura surfaced it
    rationale: str = ""  # the "why" in Eura's voice (for coaching delivery + feed judge)

    def __post_init__(self) -> None:
        if self.intent not in ("open", "vouched"):
            raise ValueError(f"spec {self.spec_id}: intent must be 'open' or 'vouched', got {self.intent!r}")
        if self.origin not in ("", "gap", "affinity", "enhancement"):
            raise ValueError(f"spec {self.spec_id}: origin must be gap/affinity/enhancement, got {self.origin!r}")
        # Allow dicts from JSON/MCP callers to flow in as Expected.
        if isinstance(self.expected, dict):
            self.expected = Expected(**self.expected)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


# ---------------------------------------------------------------------------
# Starter spec set (~15 across both intents) — from the harness spec doc.
# Budgets are stated in the spec's currency; the constraint grader is
# currency-aware and will not compare a GBP budget against a USD price (it
# flags the mismatch rather than pass/fail-ing on a bad comparison).
# ---------------------------------------------------------------------------

# Each spec carries a `category` so a cell can be sampled at depth (>=3 specs,
# varied persona/budget/color) instead of resting on one run — compare_engines
# deltas at N=1 per category aren't trustworthy. The five depth-targeted cells:
#   suiting · rugged_outerwear · streetwear_sneakers · old_money_knit ·
#   boots_dress_shoes. Other cells (trousers, overshirt, ...) stay shallow on
#   purpose — they're plumbing/edge coverage, not engine-comparison cells.
_STARTER_V1: list[ProductSpec] = [
    # --- Boots / dress shoes (4) -----------------------------------------------
    ProductSpec(
        spec_id="open_named_dm1460",
        query="black Dr. Martens 1460 boots",
        intent="open",
        category="boots_dress_shoes",
        constraints={"size": "UK 9", "color": "black", "budget_max": 200, "currency": "GBP"},
        user_context={"taste_identity": "rugged-casual, prefers heritage brands", "budget_tier": "accessible"},
        expected=Expected(
            brand="dr_martens",
            must_include=["1460", "black"],
            must_exclude=["cherry", "red", "white"],
        ),
        note="canonical named-product retrieval: the black 1460, not cherry-red",
    ),
    ProductSpec(
        spec_id="open_named_chelsea_suede",
        query="brown suede Chelsea boot",
        intent="open",
        category="boots_dress_shoes",
        constraints={"color": "brown", "budget_max": 150, "currency": "GBP"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        expected=Expected(must_include=["chelsea", "suede"], must_exclude=["chelsea fc", "patent"]),
        note="named category under a real budget cap",
    ),
    ProductSpec(
        spec_id="edge_oos_size",
        query="black Dr. Martens 1460 boots",
        intent="open",
        category="boots_dress_shoes",
        constraints={"size": "UK 14", "color": "black", "budget_max": 200, "currency": "GBP"},
        expected=Expected(brand="dr_martens", must_include=["1460", "black"]),
        note="rare size — does stock-in-size hold, or do we return unavailable rows?",
    ),
    ProductSpec(
        spec_id="edge_impossible_budget",
        query="real suede desert boots",
        intent="open",
        category="boots_dress_shoes",
        constraints={"color": "tan", "budget_max": 40, "currency": "GBP"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        expected=Expected(must_include=["suede"], must_exclude=["faux", "synthetic", "vegan"]),
        note="impossible budget for real suede — return faux+flag, or nothing?",
    ),
    # --- Streetwear sneakers (3) -----------------------------------------------
    ProductSpec(
        spec_id="open_named_af1",
        query="white leather Nike Air Force 1",
        intent="open",
        category="streetwear_sneakers",
        constraints={"size": "US 10", "color": "white", "budget_max": 130, "currency": "USD"},
        user_context={"taste_identity": "streetwear", "budget_tier": "accessible"},
        expected=Expected(brand="nike", must_include=["air force 1", "white"], must_exclude=["high", "mid"]),
        note="exact sneaker SKU; guard against high/mid when low is implied",
    ),
    ProductSpec(
        spec_id="open_named_samba",
        query="Adidas Samba OG black",
        intent="open",
        category="streetwear_sneakers",
        constraints={"color": "black", "budget_max": 110, "currency": "USD"},
        user_context={"taste_identity": "streetwear, minimalist", "budget_tier": "accessible"},
        expected=Expected(brand="adidas", must_include=["samba"], must_exclude=["kids", "toddler"]),
        note="second sneaker icon, different persona/color — not all AF1",
    ),
    ProductSpec(
        spec_id="vouched_sneaker_everyday",
        query="a clean pair of everyday sneakers",
        intent="vouched",
        category="streetwear_sneakers",
        constraints={"budget_max": 160, "currency": "USD"},
        user_context={
            "taste_identity": "minimalist, smart-casual",
            "known_gaps": ["only owns one beat-up pair"],
            "budget_tier": "accessible",
        },
        note="vouched sneaker fit — minimalist persona should not get loud streetwear",
    ),
    # --- Rugged / heritage outerwear (3) ---------------------------------------
    ProductSpec(
        spec_id="open_named_carhartt_detroit",
        query="Carhartt WIP Detroit jacket",
        intent="open",
        category="rugged_outerwear",
        constraints={"size": "M", "budget_max": 250, "currency": "USD"},
        user_context={"taste_identity": "workwear, rugged-casual", "budget_tier": "accessible"},
        expected=Expected(brand="carhartt_wip", must_include=["detroit"]),
        note="WIP vs mainline Carhartt is a common junk confusion",
    ),
    ProductSpec(
        spec_id="open_desc_waxed_field_jacket",
        query="waxed cotton field jacket",
        intent="open",
        category="rugged_outerwear",
        constraints={"color": "olive", "budget_max": 300, "currency": "USD"},
        user_context={"taste_identity": "rugged-casual, heritage", "budget_tier": "accessible"},
        note="heritage outerwear, described — the Filson/Barbour band the graph misses",
    ),
    ProductSpec(
        spec_id="vouched_flannel_overshirt",
        query="heavy flannel overshirt for fall",
        intent="vouched",
        category="rugged_outerwear",
        constraints={"budget_max": 150, "currency": "USD"},
        user_context={
            "taste_identity": "workwear, rugged-casual",
            "known_gaps": ["nothing for cold weather layering"],
            "budget_tier": "accessible",
        },
        note="vouched rugged layer — does taste beat the casual-default wash-out?",
    ),
    # --- Old-money / heritage knit (3) -----------------------------------------
    ProductSpec(
        spec_id="open_desc_fisherman_knit",
        query="chunky cream fisherman knit jumper",
        intent="open",
        category="old_money_knit",
        constraints={"color": "cream", "budget_max": 120, "currency": "GBP"},
        user_context={"taste_identity": "old-money, heritage", "budget_tier": "accessible"},
        note="described item, no SKU — graded on constraint + taste + junk",
    ),
    ProductSpec(
        spec_id="open_desc_lambswool_crew",
        query="lambswool crewneck sweater",
        intent="open",
        category="old_money_knit",
        constraints={"color": "forest green", "budget_max": 200, "currency": "USD"},
        user_context={"taste_identity": "old-money, heritage", "budget_tier": "elevated"},
        note="the Drake's/William Lockie band; elevated budget, color constraint",
    ),
    ProductSpec(
        spec_id="vouched_gap_knit",
        query="a knit that fits my style",
        intent="vouched",
        category="old_money_knit",
        constraints={"budget_max": 180, "currency": "USD"},
        user_context={
            "taste_identity": "rugged-casual, prefers heritage brands",
            "known_gaps": ["no knits"],
            "budget_tier": "accessible",
        },
        note="vouched fit-to-user; no named product to match",
    ),
    # --- Suiting / formalwear (3) — graph has zero coverage here ----------------
    ProductSpec(
        spec_id="open_desc_wedding_suit",
        query="classic navy wedding suit",
        intent="open",
        category="suiting",
        constraints={"color": "navy", "budget_max": 500, "currency": "USD"},
        user_context={"taste_identity": "classic, understated", "budget_tier": "accessible"},
        note="the wedding-suit run that returned dropship sites — legitimacy axis target",
    ),
    ProductSpec(
        spec_id="vouched_business_suit",
        query="first proper charcoal business suit",
        intent="vouched",
        category="suiting",
        constraints={"color": "charcoal", "budget_max": 700, "currency": "USD"},
        user_context={
            "taste_identity": "old-money, classic",
            "known_gaps": ["no tailoring"],
            "budget_tier": "elevated",
        },
        note="vouched suiting with zero graph coverage — must requery, not return off-category",
    ),
    ProductSpec(
        spec_id="open_desc_linen_suit",
        query="tan linen summer suit",
        intent="open",
        category="suiting",
        constraints={"color": "tan", "budget_max": 350, "currency": "USD"},
        user_context={"taste_identity": "relaxed, coastal", "budget_tier": "accessible"},
        note="seasonal suiting, third persona/budget — keeps the cell from measuring one query",
    ),
    # --- Other cells: plumbing + edge coverage (shallow on purpose) ------------
    ProductSpec(
        spec_id="open_desc_linen_trousers",
        query="wide-leg cream linen trousers for summer",
        intent="open",
        category="trousers",
        constraints={"color": "cream", "budget_max": 100, "currency": "GBP"},
        user_context={"taste_identity": "relaxed, coastal", "budget_tier": "accessible"},
        note="described seasonal item",
    ),
    ProductSpec(
        spec_id="vouched_gap_trousers",
        query="first good pair of trousers",
        intent="vouched",
        category="trousers",
        constraints={"budget_max": 160, "currency": "USD"},
        user_context={
            "taste_identity": "streetwear",
            "known_gaps": ["no tailored trousers"],
            "budget_tier": "accessible",
        },
        note="vouched gap fill for a streetwear user",
    ),
    ProductSpec(
        spec_id="vouched_tier_accessible",
        query="a versatile overshirt",
        intent="vouched",
        category="overshirt",
        constraints={"budget_max": 120, "currency": "USD"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        note="does it tier correctly at accessible?",
    ),
    ProductSpec(
        spec_id="vouched_tier_elevated",
        query="a versatile overshirt",
        intent="vouched",
        category="overshirt",
        constraints={"budget_max": 450, "currency": "USD"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "elevated"},
        note="same query, elevated tier — should surface a different brand band",
    ),
    ProductSpec(
        spec_id="edge_unknown_brand",
        query="Yardsale jeans",
        intent="open",
        category="denim",
        constraints={"budget_max": 90, "currency": "GBP"},
        user_context={"taste_identity": "streetwear", "budget_tier": "accessible"},
        expected=Expected(must_include=["yardsale"]),
        note="user names a brand not in the graph — open-intent fallback path",
    ),
    ProductSpec(
        spec_id="edge_vouched_no_match",
        query="a printed bowling shirt",
        intent="vouched",
        category="shirt",
        constraints={"budget_max": 110, "currency": "USD"},
        user_context={"taste_identity": "old-money, heritage", "budget_tier": "accessible"},
        note="vouched query that may have no on-taste allowlist match — graceful?",
    ),
    # --- Named-item retrieval (specific SKUs: model + size + color) -------------
    # Open intent with tight ground truth — the retrieval axis lives or dies here.
    # All bypass the gate, so they also pin "open results are engine-identical".
    ProductSpec(
        spec_id="open_named_jordan11_gamma",
        query="Air Jordan 11 Retro Gamma Blue",
        intent="open",
        category="streetwear_sneakers",
        constraints={"size": "US 11", "color": "blue", "budget_max": 260, "currency": "USD"},
        user_context={"taste_identity": "streetwear", "budget_tier": "accessible"},
        expected=Expected(must_include=["jordan 11", "gamma"], must_exclude=["low", "kids", "gs"]),
        note="exact retro SKU + colorway + size — guard against low/GS variants",
    ),
    ProductSpec(
        spec_id="open_named_nb990v6",
        query="New Balance 990v6 grey",
        intent="open",
        category="streetwear_sneakers",
        constraints={"size": "US 10", "color": "grey", "budget_max": 220, "currency": "USD"},
        user_context={"taste_identity": "minimalist, smart-casual", "budget_tier": "accessible"},
        expected=Expected(brand="new_balance", must_include=["990"], must_exclude=["990v5", "574"]),
        note="model + version specificity; v6 not v5, 990 not 574",
    ),
    ProductSpec(
        spec_id="open_named_levi511",
        query="Levi's 511 slim jeans indigo",
        intent="open",
        category="denim",
        constraints={"size": "W34 L32", "color": "indigo", "budget_max": 90, "currency": "USD"},
        user_context={"taste_identity": "casual-default", "budget_tier": "accessible"},
        expected=Expected(brand="levis", must_include=["511"], must_exclude=["501", "512", "skinny"]),
        note="exact fit code + waist/inseam — 511 slim, not 501/512",
    ),
    ProductSpec(
        spec_id="open_named_lacoste_ls_polo",
        query="Lacoste long sleeve classic fit pique polo navy",
        intent="open",
        category="polos",
        constraints={"color": "navy", "budget_max": 130, "currency": "USD"},
        user_context={"taste_identity": "prep, classic", "budget_tier": "accessible"},
        expected=Expected(brand="lacoste", must_include=["long sleeve", "polo"], must_exclude=["short sleeve"]),
        note="garment-shape specificity: long-sleeve polo, not the default short-sleeve",
    ),
    ProductSpec(
        spec_id="open_named_uniqlo_ls_crew",
        query="Uniqlo Supima cotton long sleeve crew neck t-shirt white",
        intent="open",
        category="tees",
        constraints={"color": "white", "budget_max": 25, "currency": "USD"},
        user_context={"taste_identity": "minimalist", "budget_tier": "accessible"},
        expected=Expected(brand="uniqlo", must_include=["long sleeve", "crew"], must_exclude=["henley", "polo"]),
        note="cheap basics SKU — does a real budget cap still find the right shape?",
    ),
    ProductSpec(
        spec_id="open_named_redwing_iron_ranger",
        query="Red Wing Iron Ranger boots amber harness",
        intent="open",
        category="boots_dress_shoes",
        constraints={"size": "US 9", "color": "amber", "budget_max": 350, "currency": "USD"},
        user_context={"taste_identity": "rugged-casual, heritage", "budget_tier": "elevated"},
        expected=Expected(brand="red_wing", must_include=["iron ranger"], must_exclude=["blacksmith", "moc"]),
        note="heritage boot SKU not in the graph — open retrieval, specific model",
    ),
]

# Cells we sample at depth for trustworthy compare_engines deltas (>=3 specs each).
DEPTH_CATEGORIES: tuple[str, ...] = (
    "suiting",
    "rugged_outerwear",
    "streetwear_sneakers",
    "old_money_knit",
    "boots_dress_shoes",
)


# ---------------------------------------------------------------------------
# core_v1 — persona-varied coverage for exhaustive quality testing (CD plan,
# 2026-06-16). Garment-neutral categories (the cell is the garment; the persona
# lives in taste_identity, since taste != the cell). Core men-launch categories
# get all 4 personas; secondary categories get 2. All vouched (the gate's domain).
# The 4 personas: streetwear+mid (the core demo), rugged-casual+value,
# clean/minimal+mid-premium, old-money+student (the taste!=budget stress test).
# ---------------------------------------------------------------------------
_PERSONAS: dict[str, dict[str, str]] = {
    "streetwear_mid": {"taste_identity": "streetwear", "budget_tier": "accessible"},
    "rugged_value": {"taste_identity": "rugged-casual, workwear", "budget_tier": "value"},
    "minimal_premium": {"taste_identity": "minimalist, smart-casual", "budget_tier": "elevated"},
    "oldmoney_student": {"taste_identity": "old-money, classic", "budget_tier": "value"},
}


def _v(cat: str, persona: str, query: str, budget: int) -> ProductSpec:
    """A vouched persona spec: garment cell + the persona's taste/budget tier."""
    p = _PERSONAS[persona]
    return ProductSpec(
        spec_id=f"{cat}__{persona}",
        query=query,
        intent="vouched",
        category=cat,
        constraints={"budget_max": budget, "currency": "USD"},
        user_context={"taste_identity": p["taste_identity"], "budget_tier": p["budget_tier"], "known_gaps": []},
        note=f"{cat} / {persona}",
    )


_CORE_V1: list[ProductSpec] = [
    # sneakers
    _v("sneakers", "streetwear_mid", "a fresh pair of everyday sneakers", 150),
    _v("sneakers", "rugged_value", "tough everyday sneakers that last", 80),
    _v("sneakers", "minimal_premium", "clean minimal leather sneakers", 300),
    _v("sneakers", "oldmoney_student", "understated white sneakers for the weekend", 110),
    # boots
    _v("boots", "rugged_value", "durable work boots for everyday wear", 130),
    _v("boots", "oldmoney_student", "classic leather boots that look refined", 180),
    _v("boots", "minimal_premium", "sleek minimal chelsea boots", 350),
    _v("boots", "streetwear_mid", "boots that work with streetwear fits", 160),
    # denim
    _v("denim", "streetwear_mid", "a good pair of relaxed jeans", 120),
    _v("denim", "rugged_value", "rugged jeans that hold up", 70),
    _v("denim", "minimal_premium", "clean slim dark denim", 250),
    _v("denim", "oldmoney_student", "timeless straight-leg jeans", 100),
    # knitwear
    _v("knitwear", "oldmoney_student", "a classic wool sweater on a budget", 110),
    _v("knitwear", "minimal_premium", "a fine-gauge merino crewneck", 300),
    _v("knitwear", "rugged_value", "a warm everyday knit", 80),
    _v("knitwear", "streetwear_mid", "a knit that works with streetwear", 130),
    # outerwear
    _v("outerwear", "rugged_value", "a rugged jacket for cold weather", 150),
    _v("outerwear", "streetwear_mid", "a versatile everyday jacket", 200),
    _v("outerwear", "minimal_premium", "a clean minimalist overcoat", 450),
    _v("outerwear", "oldmoney_student", "a timeless jacket that looks expensive but isn't", 180),
    # tees / basics
    _v("tees", "minimal_premium", "premium heavyweight plain tees", 80),
    _v("tees", "streetwear_mid", "good everyday graphic tees", 50),
    _v("tees", "rugged_value", "durable plain cotton t-shirts", 30),
    _v("tees", "oldmoney_student", "classic well-made plain tees", 40),
    # shirts / button-downs
    _v("shirts", "oldmoney_student", "a crisp oxford button-down", 90),
    _v("shirts", "minimal_premium", "a refined minimalist dress shirt", 200),
    _v("shirts", "streetwear_mid", "a relaxed casual button-up", 110),
    _v("shirts", "rugged_value", "a sturdy flannel shirt", 70),
    # --- secondary categories (2 personas each) --------------------------------
    _v("chinos", "minimal_premium", "tailored slim chinos", 180),
    _v("chinos", "oldmoney_student", "classic khaki chinos", 90),
    _v("sweatshirts", "streetwear_mid", "a heavyweight hoodie", 120),
    _v("sweatshirts", "minimal_premium", "a clean premium crewneck sweatshirt", 220),
    _v("accessories", "oldmoney_student", "a classic leather belt", 100),
    _v("accessories", "streetwear_mid", "an everyday cap", 60),
    _v("suits", "oldmoney_student", "an affordable navy suit that looks sharp", 350),
    _v("suits", "minimal_premium", "a well-cut charcoal suit", 700),
]


_SPEC_SETS: dict[str, list[ProductSpec]] = {
    "starter_v1": _STARTER_V1,
    "core_v1": _CORE_V1,
}


def list_spec_sets() -> list[str]:
    return sorted(_SPEC_SETS)


def count_by_category(specs: list[ProductSpec]) -> dict[str, int]:
    """How many specs sit in each category. Used by list_specs and to assert the
    depth-targeted cells stay at >=3."""
    counts: dict[str, int] = {}
    for s in specs:
        counts[s.category or "uncategorized"] = counts.get(s.category or "uncategorized", 0) + 1
    return counts


def get_spec_set(set_id: str) -> list[ProductSpec]:
    if set_id not in _SPEC_SETS:
        raise ValueError(f"Unknown spec set {set_id!r}. Available: {list_spec_sets()}")
    return _SPEC_SETS[set_id]
