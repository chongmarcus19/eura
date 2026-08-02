"""R3 Pass C (C3) — ONE identity key across every site that builds one.

Seven places built a `(title, source)`-shaped key; six did it by hand with `.strip().lower()`,
which is one transform short of what the card RESOLVER uses. So `_resolve_card` could FIND a card
and `_add_disliked` could PIN it under a different key, and the exclusion would silently miss.

The gate that matters most here is change_rate: `mart._entry_key` feeds `feed_delta`, and 1.75 is a
locked default. Re-key five sites, miss the sixth, and the number moves for a reason that has
nothing to do with behaviour.
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.identity import IDENTITY_SITES, collapse, normalize_key, product_identity
from services.mart.harness.mart import TERM_MAX_LEN, _clean_term, _entry_key, _match_key, feed_delta

# Titles that separate the two normalizations. Every one of these is a shape the feed pipeline
# actually emits (board #12: entity-encoded titles are where the Phase 1 contamination came from).
_TRICKY = [
    ("Levi&#39;s 501", "levi's 501"),
    ("Levi&#x27;s 501", "levi's 501"),
    ("A&amp;F Heavyweight Tee", "a&f heavyweight tee"),
    ("  Taylor   Stitch\tOxford\n", "taylor stitch oxford"),
    # Escaped, not literal: a bare NBSP in source is invisible to a reviewer and ruff flags it.
    ("Nautica\xa0Men\xa0's Tee", "nautica men 's tee"),
    ("MiXeD CaSe", "mixed case"),
]


@pytest.mark.parametrize("raw,expected", _TRICKY)
def test_normalize_key_decodes_collapses_and_folds(raw, expected):
    assert normalize_key(raw) == expected


def test_normalize_key_never_truncates():
    # Two long titles sharing an 80-char prefix must NOT collapse — that is the P2 mis-target class.
    a = "Taylor Stitch The Organic Cotton Long Sleeve Utility Shirt in Faded Olive Herringbone AAA"
    b = "Taylor Stitch The Organic Cotton Long Sleeve Utility Shirt in Faded Olive Herringbone BBB"
    assert len(a) > TERM_MAX_LEN and normalize_key(a) != normalize_key(b)


def test_the_two_functions_that_stay_separate_and_how_they_differ():
    """The C3 question, pinned. It is NOT `_match_key` vs `_std_id` — those are now identical."""
    raw = "  A&amp;F   Heavyweight  Tee  "
    # 1. `_match_key` IS the identity normalizer: unbounded, lowercased.
    assert _match_key(raw) == normalize_key(raw) == "a&f heavyweight tee"
    # 2. `_clean_term` shares only `collapse`: bounded, and CASE-PRESERVING because a ledger term is
    #    read back to the user. Lowercasing it would put "nike" in the activity panel.
    assert _clean_term(raw) == "A&F Heavyweight Tee"
    assert collapse(raw) == "A&F Heavyweight Tee"
    long_term = "x" * (TERM_MAX_LEN + 40)
    assert len(_clean_term(long_term)) == TERM_MAX_LEN
    assert len(normalize_key(long_term)) == TERM_MAX_LEN + 40  # identities are never bounded


def test_every_identity_site_agrees_on_the_same_input():
    """The registry. A seventh site cannot be added by hand without joining IDENTITY_SITES or
    failing here — which is the whole point, since the failure mode is silent."""
    item = {"type": "item", "title": " Levi&#39;s   501 ", "source": " Macy&#39;s "}
    expected = product_identity(item)
    assert expected == ("levi's 501", "macy's")

    for module_path, func_name in IDENTITY_SITES:
        fn = getattr(importlib.import_module(module_path), func_name)
        got = fn(item)
        # `_entry_key` is a 3-tuple ("item", title, source); the rest are 2-tuples.
        got = tuple(got[1:]) if got[0] == "item" and len(got) == 3 else tuple(got)
        assert got == expected, f"{module_path}.{func_name} does not speak the shared identity key"


def test_no_unregistered_hand_rolled_identity_key():
    """Source guard. The old shape was `(x.get("title") or "").strip().lower()` — if it reappears in
    a module that builds identities, it is a new site that skipped the registry."""
    root = Path(__file__).parent.parent
    files = [
        root / "services/mart/harness/mart.py",
        root / "services/mart/harness/feed.py",
        root / "services/mart/harness/feed_blend.py",
        root / "services/mart/harness/mart_sim.py",
        root / "services/sim/harness/arc_report.py",
    ]
    pattern = re.compile(r"""get\(["']title["']\)[^)]*\)?\s*\.strip\(\)\.lower\(\)""")
    offenders = [f.name for f in files if pattern.search(f.read_text(encoding="utf-8"))]
    assert not offenders, f"hand-rolled identity key in {offenders} — use identity.product_identity"


# --------------------------------------------------------------------------------------
# change_rate — the non-negotiable gate
# --------------------------------------------------------------------------------------


def _feed(*titles):
    return {"feed": [{"type": "item", "title": t, "source": "shop.com"} for t in titles]}


def test_change_rate_is_unmoved_for_plain_titles():
    """The realistic case, and the one the locked 1.75 default was measured on. Verified against
    the 11-drop Richard arc on disk: 0 of 298 card titles normalize differently under the old
    `.strip().lower()` and the new normalizer, so change_rate there is bit-for-bit unchanged."""
    v0 = _feed("A Chino", "B Jean", "C Belt", "D Tee")
    v1 = _feed("A Chino", "E Boot", "F Watch", "G Bag")
    d = feed_delta(v0, v1)
    assert (d["kept"], d["new"], d["dropped"]) == (1, 3, 3)
    assert d["change_rate"] == 1.5


def test_entry_key_now_matches_an_entity_encoded_twin():
    """The latent divergence C3 closes. Under `.strip().lower()` these were two different items, so
    a re-served product read as one drop + one new — inflating change_rate off an encoding artifact.
    A LOOK entry still keys on look_id and is untouched."""
    assert _entry_key({"type": "item", "title": "Levi&#39;s 501", "source": "Macy's"}) == _entry_key(
        {"type": "item", "title": "Levi's 501", "source": "macy's"}
    )
    d = feed_delta(_feed("Levi&#39;s 501"), _feed("Levi's 501"))
    assert (d["kept"], d["new"], d["dropped"], d["change_rate"]) == (1, 0, 0, 0.0)
    assert _entry_key({"type": "look", "look_id": "old_money"}) == ("look", "old_money")


def test_exclusion_key_matches_what_the_resolver_found():
    """The live hazard, end to end: the resolver finds a card through `_match_key` and the ledger
    pins it through `_std_id`. Before C3 those were different transforms."""
    from services.mart.harness.mart import _std_id

    card = {"title": "Nautica Men&#39;s Crewneck T-Shirt", "source": "Macy&#39;s"}
    next_drop_candidate = {"title": "Nautica Men's Crewneck T-Shirt", "source": "Macy's"}
    assert _std_id(card) == _std_id(next_drop_candidate)
    assert _match_key(card["title"]) == _std_id(card)[0]
