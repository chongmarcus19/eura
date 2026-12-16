"""Tier 2 trigger detection — services/memory/tier2_triggers.detect_tier2_trigger.

`detect_tier2_trigger` is a CLOSED REGEX. Whether an episodic-recall probe fires is
decidable WITHOUT an LLM call, so these assert against the real function rather than
inferring from a driven run. That matters here: a previous finding ("Tier 2 never fires on
an explicit callback") was wrong precisely because the probe used "remind me" and nobody
checked the regex — it described the script, not the system, and read as a defect report
for a week.

Board #108 item 2 (first half): "remind me" — the most natural way a person asks for
recall — was not in _EXPLICIT_RECALL. Adding it is the fix under test here.

Deliberately NOT touched (a separate, investigation-first task per #108): the similarity
threshold and _POSSESSIVE_OCCASION.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.memory.tier2_triggers import _EXPLICIT_RECALL, detect_tier2_trigger


# --------------------------------------------------------------------------- #
# The fix: "remind me" in its recall sense fires.                              #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "turn",
    [
        "remind me what I wore to the interview",
        "Remind me what you suggested last time",
        "remind me which jacket we went with",
        "remind me about that wedding outfit",
        "remind me, did I wear the navy one?",
        "Hey, remind me how we styled those boots",
    ],
)
def test_remind_me_fires_explicit_recall(turn):
    # Asserted against the REAL regex, not a driven run.
    assert _EXPLICIT_RECALL.search(turn), f"_EXPLICIT_RECALL missed {turn!r}"
    # ...and the public entry point agrees. (Which string comes back depends on which
    # anchor is most specific — an occasion span can outrank the whole turn — so this
    # asserts the lookup FIRES; test_explicit_recall_embeds_the_whole_turn pins the shape.)
    assert detect_tier2_trigger(turn) is not None


# --------------------------------------------------------------------------- #
# ...and its OTHER sense — a future to-do — does not.                          #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "turn",
    [
        "remind me to buy socks",
        "can you remind me to pick up the dry cleaning",
        "remind me to order that shirt tomorrow",
    ],
)
def test_remind_me_to_do_something_is_not_recall(turn):
    """ "remind me TO x" is a reminder for the future, not a request to look at a past
    session. Firing Tier 2 on it would spend an embedding + a pgvector query on a turn
    with no past to retrieve."""
    assert not _EXPLICIT_RECALL.search(turn), f"_EXPLICIT_RECALL wrongly matched {turn!r}"


def test_remind_me_recall_still_loses_to_the_present_tense_guard():
    """The guard short-circuits before any anchor is consulted — a turn about the live
    outfit is not a memory lookup even when it says "remind me"."""
    assert detect_tier2_trigger("remind me why this outfit works, what I'm wearing right now") is None


# --------------------------------------------------------------------------- #
# Regression: the anchors that already worked still work, and the false        #
# positives the module was tuned to avoid stay out.                            #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "turn",
    [
        "remember when we picked the grey suit",
        "you suggested a chore coat",
        "we talked about layering",
        "what did I wear to the interview",
        "last time we went with loafers",
    ],
)
def test_existing_recall_anchors_unaffected(turn):
    assert detect_tier2_trigger(turn) is not None


@pytest.mark.parametrize(
    "turn",
    [
        "I'm wearing this right now",
        "what do you think of this outfit",
        "should I buy a peacoat",
        "yeah okay",
    ],
)
def test_non_recall_turns_do_not_fire(turn):
    assert detect_tier2_trigger(turn) is None


def test_explicit_recall_embeds_the_whole_turn():
    """Contract the controller depends on: an explicit-recall match returns the full turn
    (richest embedding signal), not just the matched span.

    Uses a turn that ONLY the new branch catches — no occasion word, no temporal anchor,
    and not "what I wore to..." (which the pre-existing pattern already covered)."""
    turn = "remind me which jacket we went with"
    assert detect_tier2_trigger(turn) == turn


# --------------------------------------------------------------------------- #
# WIRING: the regex above is inert unless the controller's Tier-2 retrieval     #
# consults it. `_retrieve_tier2_if_triggered` gates the pgvector query on it and    #
# sets _tier2_attempted, which the coaching prompt reads to tell "didn't ask"   #
# from "asked, found nothing". Drive that method with the retrieval stubbed —   #
# fails if detect_tier2_trigger is unwired from the call site.                  #
# --------------------------------------------------------------------------- #
import asyncio  # noqa: E402
import types  # noqa: E402


def _retrieval_for(turn, monkeypatch):
    """Run EuraController._retrieve_tier2_if_triggered unbound against a stub self, returning
    (whether retrieval was reached, the trigger string it embedded)."""
    from controller.eura_controller import EuraController

    seen = {}

    async def _fake_retrieve(*, trigger, user_id, db, openai_client):
        seen["trigger"] = trigger
        return [{"occasion": "interview"}]

    monkeypatch.setattr("services.memory.session_memory.retrieve_tier2_memory", _fake_retrieve, raising=False)

    stub = types.SimpleNamespace(user_id="u1", db=None, llm_client=None, _tier2_attempted=None)
    memories = asyncio.run(EuraController._retrieve_tier2_if_triggered(stub, turn))
    return memories, seen.get("trigger"), stub._tier2_attempted


def test_controller_tier2_retrieval_is_gated_on_the_trigger_regex(monkeypatch):
    # A turn only the new "remind me" branch catches — "remind me what I wore TO the
    # interview" would have fired anyway on the pre-existing `what I wore (for|to|...)`
    # pattern, so it proves nothing about this fix.
    turn = "remind me which jacket we went with"
    memories, trigger, attempted = _retrieval_for(turn, monkeypatch)
    assert attempted is True
    assert memories, "a 'remind me' callback must reach Tier-2 retrieval"
    assert trigger == turn


def test_controller_tier2_retrieval_skipped_when_the_regex_does_not_fire(monkeypatch):
    memories, trigger, attempted = _retrieval_for("remind me to buy socks", monkeypatch)
    assert attempted is False
    assert memories == []
    assert trigger is None, "a to-do reminder must not spend a pgvector query"
