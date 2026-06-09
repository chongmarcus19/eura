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

    def __post_init__(self) -> None:
        if self.intent not in ("open", "vouched"):
            raise ValueError(f"spec {self.spec_id}: intent must be 'open' or 'vouched', got {self.intent!r}")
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

_STARTER_V1: list[ProductSpec] = [
    # --- Open / named product: retrieval + constraint dominate -----------------
    ProductSpec(
        spec_id="open_named_dm1460",
        query="black Dr. Martens 1460 boots",
        intent="open",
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
        constraints={"color": "brown", "budget_max": 150, "currency": "GBP"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        expected=Expected(must_include=["chelsea", "suede"], must_exclude=["chelsea fc", "patent"]),
        note="named category under a real budget cap",
    ),
    ProductSpec(
        spec_id="open_named_af1",
        query="white leather Nike Air Force 1",
        intent="open",
        constraints={"size": "US 10", "color": "white", "budget_max": 130, "currency": "USD"},
        user_context={"taste_identity": "streetwear", "budget_tier": "accessible"},
        expected=Expected(brand="nike", must_include=["air force 1", "white"], must_exclude=["high", "mid"]),
        note="exact sneaker SKU; guard against high/mid when low is implied",
    ),
    ProductSpec(
        spec_id="open_named_carhartt_detroit",
        query="Carhartt WIP Detroit jacket",
        intent="open",
        constraints={"size": "M", "budget_max": 250, "currency": "USD"},
        user_context={"taste_identity": "workwear, rugged-casual", "budget_tier": "accessible"},
        expected=Expected(brand="carhartt_wip", must_include=["detroit"]),
        note="WIP vs mainline Carhartt is a common junk confusion",
    ),
    # --- Open / described: no named product, taste + junk matter ---------------
    ProductSpec(
        spec_id="open_desc_fisherman_knit",
        query="chunky cream fisherman knit jumper",
        intent="open",
        constraints={"color": "cream", "budget_max": 120, "currency": "GBP"},
        user_context={"taste_identity": "old-money, heritage", "budget_tier": "accessible"},
        note="described item, no SKU — graded on constraint + taste + junk",
    ),
    ProductSpec(
        spec_id="open_desc_linen_trousers",
        query="wide-leg cream linen trousers for summer",
        intent="open",
        constraints={"color": "cream", "budget_max": 100, "currency": "GBP"},
        user_context={"taste_identity": "relaxed, coastal", "budget_tier": "accessible"},
        note="described seasonal item",
    ),
    # --- Vouched / gap-driven: taste + allowlist compliance dominate -----------
    ProductSpec(
        spec_id="vouched_gap_knit",
        query="a knit that fits my style",
        intent="vouched",
        constraints={"budget_max": 180, "currency": "USD"},
        user_context={
            "taste_identity": "rugged-casual, prefers heritage brands",
            "known_gaps": ["no knits"],
            "budget_tier": "accessible",
        },
        note="vouched fit-to-user; no named product to match",
    ),
    ProductSpec(
        spec_id="vouched_gap_trousers",
        query="first good pair of trousers",
        intent="vouched",
        constraints={"budget_max": 160, "currency": "USD"},
        user_context={
            "taste_identity": "streetwear",
            "known_gaps": ["no tailored trousers"],
            "budget_tier": "accessible",
        },
        note="vouched gap fill for a streetwear user",
    ),
    # --- Vouched / budget-stressed: same query, two tiers ----------------------
    ProductSpec(
        spec_id="vouched_tier_accessible",
        query="a versatile overshirt",
        intent="vouched",
        constraints={"budget_max": 120, "currency": "USD"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        note="does it tier correctly at accessible?",
    ),
    ProductSpec(
        spec_id="vouched_tier_elevated",
        query="a versatile overshirt",
        intent="vouched",
        constraints={"budget_max": 450, "currency": "USD"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "elevated"},
        note="same query, elevated tier — should surface a different brand band",
    ),
    # --- Edge cases ------------------------------------------------------------
    ProductSpec(
        spec_id="edge_oos_size",
        query="black Dr. Martens 1460 boots",
        intent="open",
        constraints={"size": "UK 14", "color": "black", "budget_max": 200, "currency": "GBP"},
        expected=Expected(brand="dr_martens", must_include=["1460", "black"]),
        note="rare size — does stock-in-size hold, or do we return unavailable rows?",
    ),
    ProductSpec(
        spec_id="edge_impossible_budget",
        query="real suede desert boots",
        intent="open",
        constraints={"color": "tan", "budget_max": 40, "currency": "GBP"},
        user_context={"taste_identity": "smart-casual", "budget_tier": "accessible"},
        expected=Expected(must_include=["suede"], must_exclude=["faux", "synthetic", "vegan"]),
        note="impossible budget for real suede — return faux+flag, or nothing?",
    ),
    ProductSpec(
        spec_id="edge_unknown_brand",
        query="Yardsale jeans",
        intent="open",
        constraints={"budget_max": 90, "currency": "GBP"},
        user_context={"taste_identity": "streetwear", "budget_tier": "accessible"},
        expected=Expected(must_include=["yardsale"]),
        note="user names a brand not in the graph — open-intent fallback path",
    ),
    ProductSpec(
        spec_id="edge_vouched_no_match",
        query="a printed bowling shirt",
        intent="vouched",
        constraints={"budget_max": 110, "currency": "USD"},
        user_context={"taste_identity": "old-money, heritage", "budget_tier": "accessible"},
        note="vouched query that may have no on-taste allowlist match — graceful?",
    ),
]


_SPEC_SETS: dict[str, list[ProductSpec]] = {
    "starter_v1": _STARTER_V1,
}


def list_spec_sets() -> list[str]:
    return sorted(_SPEC_SETS)


def get_spec_set(set_id: str) -> list[ProductSpec]:
    if set_id not in _SPEC_SETS:
        raise ValueError(f"Unknown spec set {set_id!r}. Available: {list_spec_sets()}")
    return _SPEC_SETS[set_id]
