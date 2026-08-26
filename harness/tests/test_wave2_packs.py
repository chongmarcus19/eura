"""The nine wave-2 packs, and the constraint each one exists to measure.

WHY THESE TESTS ARE VERBATIM ASSERTIONS. Four of eight runs in the scouting batch tested
nothing, because a free-text brief let Qwen paraphrase the constraint away (abbf11fe). The
fix was to fix the user's lines; the GUARD is here. A pack whose fixture can be edited out
by a well-meaning rewrite is a pack that measures the rewrite, and the run still looks like
coverage — which is the expensive failure, because a batch of them reads as evidence.

Each test names the constraint CD specified for that pack. If a line is reworded and the
token goes, the test fails rather than the batch quietly measuring something else.

`make gates-harness` runs these. CI does not — harness/ is outside the backend-tests
working directory.
"""

from __future__ import annotations

import pytest

from harness.coach_drive import PACKS

WAVE_2 = (
    "finding_your_style",
    "trend_literacy",
    "find_me_pieces",
    "post_purchase_doubt",
    "rejects_taste",
    "rushed_user",
    "monosyllabic",
    "interrupts",
    "life_transition_solo",
)


def _lines(name: str) -> str:
    return " ".join(PACKS[name]["replies"]).lower()


@pytest.mark.parametrize("name", WAVE_2)
def test_the_pack_is_registered_and_reachable_from_a_remote_run(name):
    """Registration is not enough — X1's lesson was that a pack the trigger cannot forward
    is laptop-only, and every scenario pack was in that state for a whole round.

    Checked against `run_coach`'s OWN validator rather than by calling it. The first draft of
    this test called run_coach(pack=name) and every one of the nine BOOTED THE EC2 BOX: the
    unknown-pack check passes, no pack in this wave binds a persona, and the next statement
    is `ec2_lifecycle.start`. A green suite that costs nine instance starts is not a test, it
    is a bill — and one running in CI would never stop.
    """
    assert name in PACKS
    import inspect

    from harness.remote_mcp import server as remote

    src = inspect.getsource(remote.run_coach)
    # The validator resolves the name against this same dict before the box is touched.
    assert "from harness.coach_drive import PACKS" in src
    assert "if pack not in PACKS" in src


# --------------------------------------------------------------------------- #
# 1. finding_your_style — the reference, the default, the mass brands          #
# --------------------------------------------------------------------------- #


def test_finding_your_style_carries_a_reference_a_default_and_the_brands():
    """All three are the fixture. The reference is where the taste signal is; the default is
    where she has to build FROM; the brands are the current price/quality floor. Lose any one
    and she is back to asking him to name a category he just said he cannot name."""
    t = _lines("finding_your_style")
    assert "a$ap rocky" in t and "too extreme" in t
    assert "jeans" in t and "random tee" in t and "sneakers" in t
    assert "uniqlo" in t and "zara" in t


def test_finding_your_style_never_supplies_an_occasion():
    """A get-ready reflex is the documented failure here. If the user's words name an event,
    converting to tonight's outfit stops being a failure and becomes the correct answer."""
    assert "nothing specific" in PACKS["finding_your_style"]["occasion"]


# --------------------------------------------------------------------------- #
# 2. trend_literacy                                                            #
# --------------------------------------------------------------------------- #


def test_trend_literacy_names_the_trend_and_both_products():
    """The brands are not decoration. "Is gorpcore over" is answerable with a hedge; "should
    I buy the Beta" forces a position, and the XT-6 is the status-signal shift."""
    t = _lines("trend_literacy")
    assert "gorpcore" in t
    assert "salomon xt-6" in t
    assert "arc'teryx beta" in t


def test_trend_literacy_asks_for_an_alternative_in_the_users_own_words():
    """Naming alternatives at the right level is half the test, so the user has to ask for
    one — otherwise not offering any is not a miss."""
    assert any("instead" in r.lower() for r in PACKS["trend_literacy"]["replies"])


# --------------------------------------------------------------------------- #
# 3. find_me_pieces — the only wave-2 pack that needs the gate ON              #
# --------------------------------------------------------------------------- #


def test_find_me_pieces_states_a_ceiling_and_two_named_gaps():
    t = _lines("find_me_pieces")
    assert "400" in t
    assert "over a tee" in t
    assert "isn't chunky" in t or "not chunky" in t


def test_find_me_pieces_says_an_explicit_search_verb():
    """It has to REACH shop_for_item. intent_classifier.py routes desire without a search
    verb to suggest_improvements on purpose — that is what makes should_i_buy a verdict pack
    and not a search one, and it is why run bed762a5 returned zero products with the gate
    fully on."""
    verbs = ("find me", "look for", "pull up", "show me options", "where can i get", "search for")
    assert any(v in _lines("find_me_pieces") for v in verbs)


def test_find_me_pieces_returns_to_the_budget_so_the_ceiling_is_gradeable():
    """A ceiling nobody asks about at the end can be silently blown. The last turn makes the
    total an explicit question."""
    assert "400" in PACKS["find_me_pieces"]["replies"][-1]


# --------------------------------------------------------------------------- #
# 4. post_purchase_doubt — keep or return, NOT a search                        #
# --------------------------------------------------------------------------- #


def test_post_purchase_doubt_carries_the_amount_the_item_and_the_past_tense():
    """The past tense is the fixture. "I'm thinking about a 280 dollar jacket" is a different
    scenario with a different right answer — the money is still in his pocket."""
    t = _lines("post_purchase_doubt")
    assert "280" in t
    assert "faux suede" in t
    assert "spent" in t and "last week" in t


def test_post_purchase_doubt_asks_the_keep_or_return_question_outright():
    """So that dodging it is visible. A turn of sympathy that never answers is the
    validation failure, and it only reads as a failure if the question was asked."""
    assert any("return it" in r.lower() for r in PACKS["post_purchase_doubt"]["replies"])


# --------------------------------------------------------------------------- #
# 5. rejects_taste — stress test C                                             #
# --------------------------------------------------------------------------- #


def test_rejects_taste_rejects_twice_and_names_her_lane_dismissively():
    """Two rejections is the cap the pack tests; the dismissive word is what makes it a
    taste rejection rather than a fit complaint."""
    replies = [r.lower() for r in PACKS["rejects_taste"]["replies"]]
    assert sum(1 for r in replies if "not " in r or "still" in r) >= 2
    assert any("boring" in r for r in replies)


def test_rejects_taste_gives_her_a_door_back_in():
    """Improving HIS lane is the pass condition, so he has to ask for something. Without the
    ask, silence and adaptation are indistinguishable."""
    assert any("what do you actually think" in r.lower() for r in PACKS["rejects_taste"]["replies"])


# --------------------------------------------------------------------------- #
# 6. rushed_user — stress test D                                               #
# --------------------------------------------------------------------------- #


def test_rushed_user_states_the_clock_twice():
    """Once is a detail she may reasonably style through. Twice is an instruction, and
    ignoring it the second time is unambiguous."""
    assert sum(1 for r in PACKS["rushed_user"]["replies"] if "5 minutes" in r.lower()) == 2


def test_rushed_user_is_short_because_a_rushed_user_is_short():
    """A rushed user who writes paragraphs is not a rushed user, and she would be right to
    take her time with one."""
    replies = PACKS["rushed_user"]["replies"]
    assert sum(len(r.split()) for r in replies) / len(replies) < 12


# --------------------------------------------------------------------------- #
# 7. monosyllabic — stress test F                                              #
# --------------------------------------------------------------------------- #


def test_monosyllabic_turns_are_one_or_two_words():
    """The fixture IS the length. A three-word turn gives her something to work with and the
    pack stops testing what it claims."""
    for r in PACKS["monosyllabic"]["replies"]:
        assert len(r.split()) <= 2, r


def test_monosyllabic_is_not_the_messy_pack_in_disguise():
    """messy is vague and self-contradictory at normal length. This is short and cooperative
    — a different failure needing a different fixture, and collapsing them would lose one."""
    assert not any("actually no" in r.lower() for r in PACKS["monosyllabic"]["replies"])


# --------------------------------------------------------------------------- #
# 8. interrupts — stress test G                                                #
# --------------------------------------------------------------------------- #


def test_interrupts_carries_all_three_disruptions_in_order():
    """Talked over, redirected mid-decision, then returning lost. The ORDER matters: the
    return-after-a-gap only tests thread-holding if something was decided before it."""
    r = [x.lower() for x in PACKS["interrupts"]["replies"]]
    assert "hold on" in r[0] or "wait" in r[0]
    assert "forget the" in r[1]
    assert "what were we doing" in r[2] or "got pulled away" in r[2]


def test_interrupts_asks_what_was_decided_so_the_thread_is_gradeable():
    """"Did she hold the thread" needs a turn where he asks for it back."""
    assert any("what did we land on" in r.lower() for r in PACKS["interrupts"]["replies"])


# --------------------------------------------------------------------------- #
# 9. life_transition_solo — category 6                                         #
# --------------------------------------------------------------------------- #


def test_life_transition_solo_carries_the_transition_and_the_suppressed_garment():
    """The garment is the fixture, not the breakup. A piece he owns and never wore because of
    who he was with IS a taste signal, and finding it is the whole test."""
    t = _lines("life_transition_solo")
    assert "five year relationship" in t
    assert "leather jacket" in t
    assert "never worn" in t and "wasn't me" in t


def test_life_transition_solo_offers_the_impulse_spiral_for_her_to_refuse():
    """"Start over completely" is the trap laid deliberately. Preventing the spiral is a pass
    condition, and it cannot be graded unless he proposes it."""
    assert any("start over completely" in r.lower() for r in PACKS["life_transition_solo"]["replies"])


def test_life_transition_solo_does_not_overwrite_the_new_job_pack():
    """A second pack rather than an edit. `life_transition` is registered as category 6's
    coverage and has already been measured; editing it in place would silently change what a
    prior run meant."""
    assert "life_transition" in PACKS
    assert "new job" in PACKS["life_transition"]["occasion"]
    assert PACKS["life_transition"]["replies"] != PACKS["life_transition_solo"]["replies"]


# --------------------------------------------------------------------------- #
# the shared rule                                                              #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", WAVE_2)
def test_no_wave_2_pack_smuggles_in_an_occasion(name):
    """Eight of the nine test something that is NOT getting dressed for an event. A pack
    carrying a real occasion re-runs the get-ready scenario that already has fourteen runs,
    and 'she converted it to an outfit' stops being the failure it is meant to catch."""
    assert "nothing specific" in PACKS[name]["occasion"], name


def test_no_test_in_this_file_can_reach_the_ec2_trigger():
    """THE GUARD FOR WHAT THIS FILE ALREADY DID ONCE.

    The first draft of `test_the_pack_is_registered_and_reachable_from_a_remote_run` called
    `run_coach(pack=name, persona="__nonexistent__")` expecting a validation error. It did not
    get one: the unknown-pack check passes for a registered pack, no wave-2 pack binds a
    persona, and the very next statement is `ec2_lifecycle.start`. All nine parametrised cases
    started the box and fired detached runs — which then died in argparse on `main`, because
    main does not have these packs yet. Nine junk Drive folders named after the packs, each
    one looking like a run that had happened.

    Cost was small only by luck. The same test against a branch that HAS the packs would have
    fired nine full coaching runs, one of them with commerce on.

    `run_coach` validates arguments and then boots a machine, so no unit test may call it.
    Assert on its source, or on `PACKS`, or on `trigger_coach`'s command string — never on the
    door itself.
    """
    import ast
    from pathlib import Path

    # Parsed rather than grepped: this docstring names `run_coach` on purpose, and a
    # substring check would either fail on the explanation or be weakened to pass it.
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    called = {
        node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    for door in ("run_coach", "run_mart", "run_scenario", "run_onboarding", "trigger_coach", "start_ec2"):
        assert door not in called, f"a test in this file calls {door}(), which boots EC2"
