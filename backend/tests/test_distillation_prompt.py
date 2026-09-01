"""Guard for the distillation identity-facts few-shot leak (board #50 item C).

The distillation prompt's `identity_facts` example used realistic values
("Marcus" / "he/him" / "software engineer"). gpt-4o-mini (the distillation model)
would occasionally COPY them into a session with no stated identity — and
identity_facts is the ONLY writer of users.known_facts, so a copied value becomes
permanent, fabricated memory. Observed once live in a 2-session arc; rare and
stochastic (0/50 in isolated repro), so this guards the prompt shape rather than
asserting an LLM rate.

The fix nulls the example's identity strings and adds an explicit never-copy
rule. This test locks both, and locks that recall of genuinely-stated identity is
NOT affected at the merge layer.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.memory.distillation_service import _DISTILLATION_SYSTEM_MSG, _merge_identity_facts


def test_identity_example_has_no_realistic_pii_values():
    """The identity_facts example must not present copyable PII as JSON values."""
    msg = _DISTILLATION_SYSTEM_MSG
    # These were the leaked values — none may appear as an example VALUE
    # (i.e. quoted on the right of a colon). They may still appear in a
    # comment as an illustrative "e.g." — that's fine and instructive.
    for bad in ('"name": "Marcus"', '"pronouns": "he/him"', '"occupation": "software engineer"'):
        assert bad not in msg, f"identity example still presents copyable PII: {bad}"
    # The example fields are present but nulled, so the shape is still taught.
    assert '"name": null' in msg
    assert '"occupation": null' in msg


def test_prompt_carries_explicit_never_copy_rule():
    msg = _DISTILLATION_SYSTEM_MSG.lower()
    assert "never copy" in msg, "the anti-copy rule that guards the whole example block is missing"
    assert "format examples" in msg or "format example" in msg


def test_merge_skips_null_identity_so_absent_facts_are_not_introduced():
    """A distillation that (correctly) returns null for unstated fields must not
    introduce or overwrite anything — the leak's blast radius is contained here too."""
    existing = {"name": "Daniel"}
    new = {"name": None, "pronouns": None, "occupation": None}
    assert _merge_identity_facts(existing, new) == {"name": "Daniel"}


def test_merge_keeps_genuinely_stated_identity():
    """Recall-safety: a real, stated fact still merges through."""
    existing = {}
    new = {"name": "Daniel", "pronouns": "he/him", "occupation": "teacher"}
    assert _merge_identity_facts(existing, new) == {
        "name": "Daniel",
        "pronouns": "he/him",
        "occupation": "teacher",
    }


# --------------------------------------------------------------------------- #
# Structural backstop: ungrounded `name` never reaches known_facts             #
# --------------------------------------------------------------------------- #
from services.memory.distillation_service import _ground_identity_name  # noqa: E402

_TRANSCRIPT = (
    "User: Honestly I hate anything too baggy — I always feel best in a slim straight trouser.\n"
    "Eura: That combo is clean and proportioned."
)


def test_ungrounded_name_is_dropped():
    """The exact leak: a name the transcript never mentions must not persist."""
    out = _ground_identity_name(
        {"name": "Marcus", "pronouns": "he/him", "occupation": "software engineer"}, _TRANSCRIPT
    )
    assert "name" not in out, "a fabricated name must never reach known_facts"
    # Only `name` is grounded — paraphrasable fields are deliberately left alone.
    assert out["occupation"] == "software engineer"
    assert out["pronouns"] == "he/him"


def test_grounded_name_survives():
    t = "User: Hey, I'm Daniel by the way.\nEura: Good to know, Daniel."
    out = _ground_identity_name({"name": "Daniel"}, t)
    assert out["name"] == "Daniel"


def test_grounded_name_is_case_insensitive():
    t = "User: people call me DANIEL.\nEura: Got it."
    assert _ground_identity_name({"name": "Daniel"}, t)["name"] == "Daniel"


def test_ground_identity_name_is_noop_without_a_name():
    assert _ground_identity_name({"occupation": "teacher"}, _TRANSCRIPT) == {"occupation": "teacher"}
    assert _ground_identity_name({"name": None}, _TRANSCRIPT) == {"name": None}
    assert _ground_identity_name({"name": "  "}, _TRANSCRIPT) == {"name": "  "}
    assert _ground_identity_name({}, _TRANSCRIPT) == {}
    assert _ground_identity_name(None, _TRANSCRIPT) == {}


def test_short_fabricated_name_does_not_slip_through_as_a_substring():
    """Regression: substring matching let "Al"/"Bo" pass because they appear inside
    ordinary words ("also", "both"). Grounding matches on word boundaries."""
    t = "User: I also want both options.\nEura: Understood."
    for fake in ("Al", "Bo", "Th"):
        assert "name" not in _ground_identity_name({"name": fake}, t), f"{fake!r} slipped through"


def test_possessive_and_cased_name_still_grounds():
    """Boundary matching must not become so strict it drops real names."""
    assert _ground_identity_name({"name": "Daniel"}, "User: that's Daniel's coat")["name"] == "Daniel"
    assert _ground_identity_name({"name": "daniel"}, "User: I'm DANIEL.")["name"] == "daniel"
    # hyphenated / apostrophe names survive re.escape + \b
    assert _ground_identity_name({"name": "Jean-Luc"}, "User: I'm Jean-Luc.")["name"] == "Jean-Luc"


# --------------------------------------------------------------------------- #
# WIRING: prove distill_session_async actually applies the guard before the     #
# known_facts write. The unit tests above all pass even if the call site is     #
# deleted — this is the one that fails if the backstop is unwired.              #
# --------------------------------------------------------------------------- #
import asyncio  # noqa: E402
import json  # noqa: E402

import services.memory.distillation_service as _dsvc  # noqa: E402


class _FakeCursor:
    """Serves the two reads distill_session_async makes (turns, then known_facts)
    and records the UPDATE that would persist known_facts."""

    def __init__(self, turns, existing_known_facts):
        self._turns = turns
        self._existing = existing_known_facts
        self.known_facts_written = None
        self._last = None
        self.rowcount = 0

    def execute(self, sql, params=None):
        self._last = sql
        self.rowcount = 1
        if "UPDATE users SET known_facts" in sql:
            self.known_facts_written = json.loads(params[0])

    def fetchall(self):
        return self._turns

    def fetchone(self):
        return {"known_facts": self._existing}


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeDb:
    def __init__(self, cursor):
        self._cursor = cursor

    def get_connection(self):
        return _FakeConn(self._cursor)


def _run_distill(monkeypatch, *, transcript_turns, model_identity):
    """Drive the real distill_session_async with a stubbed LLM + DB, returning the
    known_facts dict that would have been persisted (or None if no write)."""
    cur = _FakeCursor(transcript_turns, {})

    class _FakeLLM:
        async def analyze_with_text_async(self, **kw):
            return {
                "occasion": "weekend",
                "items_worn": [],
                "decisions_made": [],
                "outcome": "unknown",
                "taste_signals": [],
                "preference_facts": [],
                "life_facts": [],
                "what_worked": [],
                "identity_facts": model_identity,
            }

    monkeypatch.setattr("services.llm.OpenAIClient", lambda *a, **k: _FakeLLM(), raising=False)
    monkeypatch.setattr("services.storage.ClosetDatabase", lambda *a, **k: _FakeDb(cur), raising=False)

    async def _fake_embed(text, llm):
        return [0.0] * 1536

    monkeypatch.setattr("services.memory.session_memory.embed_text_for_memory", _fake_embed, raising=False)

    asyncio.run(_dsvc.distill_session_async("sess-1", "user-1"))
    return cur.known_facts_written


_TURNS = [{"user_turn": "I hate anything too baggy.", "eura_response": "Noted — clean and fitted it is."}]


def test_distill_session_does_not_persist_an_ungrounded_name(monkeypatch):
    """End-to-end: the model fabricates the old example triple; the name must NOT
    reach known_facts. Fails if _ground_identity_name is unwired from the pipeline."""
    written = _run_distill(
        monkeypatch,
        transcript_turns=_TURNS,
        model_identity={"name": "Marcus", "pronouns": "he/him", "occupation": "software engineer"},
    )
    assert written is not None, "distillation should still write the non-name identity facts"
    assert "name" not in written, "an ungrounded name must never be persisted to known_facts"
    # the deliberately-ungrounded fields still persist (only `name` is guarded)
    assert written.get("occupation") == "software engineer"


def test_distill_session_persists_a_genuinely_stated_name(monkeypatch):
    """Recall-safety end-to-end: a name actually present in the transcript survives."""
    turns = [{"user_turn": "Hey, I'm Daniel.", "eura_response": "Good to meet you, Daniel."}]
    written = _run_distill(monkeypatch, transcript_turns=turns, model_identity={"name": "Daniel"})
    assert written is not None and written.get("name") == "Daniel"


def test_ground_identity_name_tolerates_a_missing_transcript():
    """Defensive: the `or ""` guard — re.search(pattern, None) would raise."""
    assert "name" not in _ground_identity_name({"name": "Marcus"}, None)


# --------------------------------------------------------------------------- #
# Speaker attribution (board #108 item 5). Observed in the 10-session arc, two   #
# sessions apart: in S2 the user reported only WHAT he wore and EURA said "navy  #
# and charcoal is clean ... keeps it from going too stiff"; in S4 Eura said "YOU #
# SAID the navy and charcoal combo felt clean, and the sneakers kept it from     #
# going too stiff." Her own words, handed back as his memory.                    #
#                                                                               #
# Replaying that transcript through the REAL distiller showed the carrier is     #
# what_worked (and sometimes taste_signals), not only preference_facts: gpt-4o-  #
# mini returned `"user said the pairing of navy and charcoal is clean"` from a   #
# transcript in which the user said no such thing. Coaching renders those under  #
# "What worked:" / "Preferences expressed:" in the prior-session block, which is #
# where the "you said" comes from. The rule covers all three user-voiced fields. #
# --------------------------------------------------------------------------- #
def test_prompt_bars_euras_own_voice_from_the_user_voiced_fields():
    msg = _DISTILLATION_SYSTEM_MSG
    low = msg.lower()
    # The transcript is speaker-labelled; the rule must anchor on those labels.
    assert '"user:"' in low and '"eura:"' in low, "the rule must name the speaker labels it relies on"
    # All three user-voiced fields are covered, not just preference_facts.
    rule_start = low.index("critical — preference_facts")
    rule = low[rule_start:]
    for field in ("preference_facts", "what_worked", "taste_signals"):
        assert field in rule, f"{field} is not covered by the speaker-attribution rule"
    # Agreement with Eura's suggestion is explicitly not a preference of the user's own.
    assert "not even when the user agrees" in rule
    # And the specific failure mode — writing "user said X" about something Eura said.
    assert '"user said x"' in rule


def test_what_worked_example_is_user_grounded():
    """The example that licensed the leak ("the tonal grey read cleaner than expected" —
    a stylist's line with no speaker) is gone; every example is now the user's report."""
    assert '"the tonal grey read cleaner than expected"' not in _DISTILLATION_SYSTEM_MSG
    assert "user said the tonal grey read cleaner" in _DISTILLATION_SYSTEM_MSG


# --------------------------------------------------------------------------- #
# WIRING: the rule above is inert unless it actually reaches the model TOGETHER  #
# with a speaker-labelled transcript — it tells the extractor to attribute by    #
# the "User:" / "Eura:" labels, so an unlabelled transcript would make it        #
# unfollowable. This drives the real distill_session_async and inspects the      #
# exact kwargs handed to the LLM. Fails if the rule is dropped from the prompt   #
# or if the transcript stops carrying speaker labels.                            #
# --------------------------------------------------------------------------- #
def test_distill_session_sends_the_attribution_rule_with_a_labelled_transcript(monkeypatch):
    captured = {}

    class _CapturingLLM:
        async def analyze_with_text_async(self, **kw):
            captured.update(kw)
            return {"occasion": None, "identity_facts": {}}

    cur = _FakeCursor(
        [
            {
                "user_turn": "I wore the navy blazer with the charcoal trousers.",
                "eura_response": "Navy and charcoal is clean, and the sneakers keep it from going too stiff.",
            }
        ],
        {},
    )
    monkeypatch.setattr("services.llm.OpenAIClient", lambda *a, **k: _CapturingLLM(), raising=False)
    monkeypatch.setattr("services.storage.ClosetDatabase", lambda *a, **k: _FakeDb(cur), raising=False)

    async def _fake_embed(text, llm):
        return [0.0] * 1536

    monkeypatch.setattr("services.memory.session_memory.embed_text_for_memory", _fake_embed, raising=False)

    asyncio.run(_dsvc.distill_session_async("sess-1", "user-1"))

    system_message = captured.get("system_message") or ""
    transcript = captured.get("prompt") or ""
    assert "CRITICAL — preference_facts" in system_message, "the attribution rule never reached the model"
    # The labels the rule attributes by are really in the transcript it attributes over.
    assert transcript.startswith("User: "), transcript
    assert "\nEura: " in transcript
    # Eura's judgment is present in the transcript — i.e. this is the shape the rule is for.
    assert "too stiff" in transcript
