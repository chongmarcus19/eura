"""A6/A7 — the state model reaches the assembled prompt, on a real controller.

Two failure modes this exists to catch, both of which have shipped before in this
codebase:

  * A SECTION GATE THAT RAISES. Every other unit test in the suite stubs the prompt
    build, so a NameError inside prompt assembly went undetected until four of six
    live turns came back "I'm having a temporary hiccup". These render the real
    thing, with the awkward inputs (`item_state` absent, a string where a dict is
    expected, junk rows in the registry).
  * A CHANNEL THAT STOPS AT THE CONTROLLER. `items_mentioned` has existed for
    months and is empty on every live coaching turn because nothing feeds it. A
    state model nothing reads is the same defect wearing a new name, so these
    assert the value lands in `_build_coaching_context` and in the rendered prompt,
    not merely in `in_session_state`.
"""

import pytest

from controller.fsm_session import FSMSession
from controller.item_state import ACCEPTED, OWNED, REJECTED
from controller.occasion_state import LOCKED, UNRESOLVED, summary as occasion_summary


class _Ctrl:
    """The two controller methods under test, on a real FSMSession.

    Deliberately NOT a full EuraController: constructing one reaches the DB pool, and
    the methods here touch nothing but `self.fsm`, `self.state.conversation_history`
    and `self.state.session_id`.
    """

    def __init__(self, occasion=None):
        from controller.eura_controller import EuraController

        self.fsm = FSMSession(user_id="u1")
        self.fsm.occasion = occasion
        self.state = type("S", (), {"conversation_history": [], "session_id": "s1"})()
        self._item_states = EuraController._item_states.__get__(self)
        self._observe_user_item_state = EuraController._observe_user_item_state.__get__(self)
        self._observe_eura_item_state = EuraController._observe_eura_item_state.__get__(self)
        self._active_occasion_locked = EuraController._active_occasion_locked.__get__(self)

    def turn(self, user, eura="", classified_occasion=None):
        self._observe_user_item_state(user, classified_occasion=classified_occasion)
        if eura:
            self._observe_eura_item_state(eura)
        self.state.conversation_history.append({"user": user, "mira": eura})


class TestControllerFold:
    def test_a_whole_arc_lands_in_state(self):
        c = _Ctrl(occasion="drinks tonight")
        c.turn("what should i wear for drinks tonight", "Navy blazer over a white oxford.")
        c.turn("yeah i've got the dark jeans and the grey tee", "Dark jeans and the grey tee, then.")
        c.turn("i don't own a field jacket", "A field jacket would finish it.")
        c.turn("yeah let's go with the field jacket", "Locked.")

        states = c._item_states()
        by_name = {s.name: s for s in states.values()}
        assert by_name["dark jeans"].ownership == OWNED
        assert by_name["field jacket"].needs_purchase is True

    def test_her_proposal_is_the_referent_for_a_bare_yes(self):
        c = _Ctrl(occasion="drinks tonight")
        c.turn("what should i wear", "Navy blazer, white oxford, dark denim.")
        c.turn("cool, lock it in", "Locked.")
        assert [s.name for s in c._item_states().values() if s.stance == ACCEPTED]

    def test_a_rejection_survives_the_five_turn_history_window(self):
        """`conversation_history` is capped at 5 exchanges; item state is not.

        This is the same decay that made the accessory ask come back before A11 made
        it sticky, and a rejection that expires is worse than one never recorded.
        """
        c = _Ctrl(occasion="drinks tonight")
        c.turn("i don't want the black chelsea boots", "Understood.")
        for i in range(8):
            c.turn(f"what about the shirt then {i}", "The oxford.")
        boots = [s for s in c._item_states().values() if "chelsea" in s.name][0]
        assert boots.stance == REJECTED

    def test_a_lock_in_locks_the_active_occasion_only(self):
        c = _Ctrl()
        c.fsm.update_in_session_state(occasion="a wedding next month and a client dinner on thursday")
        assert len(c.fsm.in_session_state["occasions"]) == 2
        c.turn("let's do the dinner first", "For the dinner: navy blazer, grey trousers.")
        assert c.fsm.occasion == "client dinner on thursday"
        c.turn("yeah the navy blazer works", "Locked.")
        rows = occasion_summary(c.fsm.in_session_state["occasions"])
        by_name = {r["name"]: r["status"] for r in rows}
        assert by_name["client dinner on thursday"] == LOCKED
        assert by_name["wedding next month"] == UNRESOLVED

    def test_the_fold_never_raises_on_junk(self):
        """It runs on EVERY coaching turn, before prompt assembly. A raise here is the
        generic api_error the user hears as "temporary hiccup"."""
        c = _Ctrl(occasion="drinks")
        for bad in ("", None, 12, "🙂🙂🙂", "a" * 5000):
            c._observe_user_item_state(bad)
            c._observe_eura_item_state(bad)


class TestPromptRender:
    def _prompt(self, ctx):
        from controller.eura_persona import get_system_prompt

        base = {"transcript": "what should i wear", "modality": "voice"}
        return get_system_prompt("fashion_question", coaching_context={**base, **ctx})

    def test_the_state_block_renders_with_real_values(self):
        out = self._prompt(
            {
                "item_state": {
                    "items": ["navy:polo"],
                    "owns": ["navy polo"],
                    "rejected": ["black chelsea boots"],
                    "needs_purchase": [],
                    "unengaged": [],
                }
            }
        )
        assert "WHAT HE HAS" in out
        # T2 relabelled this line ("HE OWNS — name these plainly, no hedge") so the
        # confident majority is visibly distinct from the hedged minority. Assert on
        # the CONTENT rather than the exact label, which is copy and will move again.
        assert "HE OWNS" in out
        assert "navy polo" in out
        assert "HE'S SAID NO TO: black chelsea boots" in out
        # An empty bucket is DROPPED, not rendered as a label with nothing after it —
        # "HE'D HAVE TO BUY:" alone on a line reads as a fact about an empty list.
        assert "  HE'D HAVE TO BUY:" not in out
        assert "{item_state_block}" not in out

    def test_the_section_is_absent_when_nothing_is_recorded(self):
        assert "WHAT HE HAS" not in self._prompt({})
        assert "WHAT HE HAS" not in self._prompt({"item_state": {"items": []}})

    def test_the_multi_occasion_section_needs_two(self):
        one = self._prompt({"occasions": [{"name": "wedding", "status": "unresolved"}]})
        assert "MORE THAN ONE THING OPEN" not in one
        two = self._prompt(
            {
                "occasions": [
                    {"name": "wedding next month", "status": "unresolved"},
                    {"name": "client dinner on thursday", "status": "locked"},
                ]
            }
        )
        assert "MORE THAN ONE THING OPEN" in two
        assert "wedding next month — nothing proposed yet" in two
        assert "client dinner on thursday — settled" in two
        assert "{occasion_block}" not in two

    @pytest.mark.parametrize(
        "ctx",
        [
            {"item_state": "not a dict"},
            {"item_state": {"items": ["x"], "owns": None, "rejected": ["", "  ", None]}},
            {"occasions": "not a list"},
            {"occasions": [None, {}, "junk", {"name": "wedding"}, {"name": "a funeral"}]},
        ],
        ids=["state-string", "state-blank-rows", "occasions-string", "occasions-junk"],
    )
    def test_a_malformed_context_does_not_break_assembly(self, ctx):
        """A section gate cannot assume its input types — `color_palette` arriving as
        the string "winter" is the precedent, and it raised inside prompt assembly."""
        out = self._prompt(ctx)
        assert out and len(out) > 1000

    def test_verdict_active_still_renders_last(self):
        """The invariant from the authority grant: insertion order is recency, and
        verdict_active's job is overriding two core sections."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS

        assert list(_CONDITIONAL_SECTIONS)[-1] == "verdict_active"


class TestRecapFloor:
    """A5 — the recap doubles as the floor behind the validity check.

    If the post-generation chain empties a turn, the voice path hands Hume an empty
    utterance and the user hears silence — worse than anything the chain removed. The
    recap is the right floor because it is the one sentence that is always true: it
    is assembled from things HE said, so it cannot invent a garment.
    """

    def _floor(self, states, occasion=None):
        """The exact expression the controller's empty-response branch evaluates."""
        from controller.item_state import render_recap

        return render_recap(states, occasion) or "You're good."

    def test_it_recaps_what_he_settled(self):
        from controller.item_state import observe_eura_turn, observe_user_turn

        states = {}
        keys = observe_eura_turn(states, "Navy blazer, white oxford, dark denim.", turn=1)
        observe_user_turn(states, "lock it in", turn=2, eura_proposed=keys)
        out = self._floor(states)
        assert out.startswith("Locked:")
        assert "navy blazer" in out

    def test_it_never_invents_a_garment(self):
        """Nothing settled -> the generic line, not a guess. An empty recap and a
        fabricated one are both failures; only one of them is recoverable."""
        assert self._floor({}) == "You're good."

    def test_a_rejected_piece_is_not_in_the_floor(self):
        from controller.item_state import observe_eura_turn, observe_user_turn

        states = {}
        keys = observe_eura_turn(states, "Navy blazer and black chelsea boots.", turn=1)
        observe_user_turn(states, "that works", turn=2, eura_proposed=keys)
        observe_user_turn(states, "actually i don't want the black chelsea boots", turn=3)
        out = self._floor(states)
        assert "chelsea" not in out and "navy blazer" in out

    def test_the_controller_branch_exists_and_reads_the_recap(self):
        """A floor that is never wired is the same defect as no floor. Asserts the
        source, because reproducing an empty post-chain response end-to-end needs a
        live model call."""
        import inspect

        from controller import eura_controller

        src = inspect.getsource(eura_controller.EuraController.process_user_request)
        assert 'if not (final_response or "").strip():' in src
        assert "_items.render_recap(" in src


class TestAccessorySuppressionOnLockIn:
    """A11 — "never after lock-in", where lock-in is PER OCCASION.

    "ok that's the dinner sorted" settles the dinner and leaves the wedding open, so
    `user_closed` is correctly False and the session-level suppressor does not fire.
    A live multi_occasion run answered that exact turn with "You wearing a watch or a
    chain with that blazer?" — the A11 failure, one gate short.
    """

    def _prompt(self, **ctx):
        from controller.eura_persona import get_system_prompt

        base = {
            "transcript": "ok that's the dinner sorted",
            "modality": "voice",
            # Three prior Eura turns is the 5C.1 firing precondition.
            # Three prior Eura turns is the 5C.1 firing precondition. The prefixes are
            # "Eura:" / "User:" exactly — `_eura_turns` does a startswith on the
            # capitalised form, so an uppercase fixture parses to ZERO turns and
            # silently disables the gate this test is about. The control test below
            # exists because the first draft of this file did precisely that.
            "recent_conversation": (
                "User: a\nEura: Navy blazer, dark trousers.\n"
                "User: b\nEura: A white oxford under it.\n"
                "User: c\nEura: Dark leather shoes, then."
            ),
        }
        return get_system_prompt("fashion_question", coaching_context={**base, **ctx})

    def test_the_beat_fires_while_the_occasion_is_open(self):
        """The control, and it is load-bearing: without it a suppressor that disabled
        the beat unconditionally — or a fixture that never fired it — would pass the
        test below. The first draft of this file did exactly that."""
        assert "ACCESSORY BEAT" in self._prompt(occasion_locked=False)

    def test_a_settled_occasion_suppresses_the_beat(self):
        assert "ACCESSORY BEAT" not in self._prompt(occasion_locked=True)

    def test_the_controller_derives_it_from_the_registry(self):
        from controller.occasion_state import LOCKED, mark, register

        c = _Ctrl()
        c.fsm.in_session_state["occasions"] = register([], ["wedding next month", "client dinner on thursday"], 1)
        c.fsm.occasion = "client dinner on thursday"
        assert c._active_occasion_locked() is False
        mark(c.fsm.in_session_state["occasions"], "client dinner on thursday", LOCKED, turn=4)
        assert c._active_occasion_locked() is True

    def test_steering_to_the_open_occasion_reopens_the_beat(self):
        """Accessories for the wedding are a fair question once the wedding is what
        she is building. Keyed on the ACTIVE occasion for exactly this reason."""
        from controller.occasion_state import LOCKED, mark, register

        c = _Ctrl()
        c.fsm.in_session_state["occasions"] = register([], ["wedding next month", "client dinner on thursday"], 1)
        c.fsm.occasion = "client dinner on thursday"
        mark(c.fsm.in_session_state["occasions"], "client dinner on thursday", LOCKED, turn=4)
        assert c._active_occasion_locked() is True
        c.fsm.occasion = "wedding next month"
        assert c._active_occasion_locked() is False

    def test_it_never_raises_without_a_registry(self):
        c = _Ctrl(occasion="drinks tonight")
        assert c._active_occasion_locked() is False
        c.fsm.in_session_state["occasions"] = "not a list"
        assert c._active_occasion_locked() is False


class TestOccasionIsActiveOnTheTurnItIsNamed:
    """T3 (2026-08-25) — the floor was absent, not out-ranked.

    Every floor reader keys on `fsm.occasion`, and it used to be set by
    `_update_fsm_from_handler_result` — which runs AFTER the coaching call. So on the
    turn a user first names a funeral, the `occasion_floor` section did not render and
    `detect_unqualified_superlative` ran with floor_occasion=False. Run f2549f27 opened
    a funeral with a graphic tee, cargos and a bomber, and the user had to object.

    These assert the occasion is live BEFORE the handler would run, from both sources.
    """

    def test_the_utterance_sets_the_active_occasion_on_turn_one(self):
        c = _Ctrl()
        c.turn("i've got a funeral service on saturday — what should i wear")
        assert c.fsm.occasion and "funeral" in c.fsm.occasion.lower()

    def test_the_subject_dropped_opener_also_sets_it(self):
        """The commonest spoken shape, and the one every pack was blind to: the packs
        are written with "i've got", and `_INTRO_RE` had `i got` but not a bare `got`.
        """
        c = _Ctrl()
        c.turn("got a funeral service on saturday, what should i wear")
        assert c.fsm.occasion and "funeral" in c.fsm.occasion.lower()

    def test_the_classifier_is_the_fallback_when_the_utterance_registers_nothing(self):
        """`mentioned_occasions` needs an introduction frame and an occasion head. When
        it finds neither, the classifier's extraction is what the turn has — and it used
        to arrive a turn late."""
        c = _Ctrl()
        c.turn("what do i put on saturday", classified_occasion="a funeral")
        assert c.fsm.occasion == "a funeral"

    def test_the_utterance_outranks_the_classifier(self):
        """The registry's own source is trustworthy; the classifier's is inferred. When
        both speak, the words the user actually said win."""
        c = _Ctrl()
        c.turn("i've got a job interview on monday", classified_occasion="work")
        assert c.fsm.occasion and "interview" in c.fsm.occasion.lower()

    def test_a_negated_mention_does_not_become_the_occasion(self):
        """F18 — the phantom-displacement surface this change touches. "this isn't a
        wedding" must not put a wedding on his calendar, and an early-firing classifier
        occasion makes that failure MORE likely, not less."""
        c = _Ctrl()
        c.turn("this isn't a wedding, but i need to look sharp friday")
        assert c.fsm.occasion is None or "wedding" not in (c.fsm.occasion or "").lower()

    def test_a_floor_occasion_is_not_displaced_by_a_later_inferred_one(self):
        """Inherited from `update_in_session_state` rather than re-answered here. On an
        interview turn the classifier once inferred an occasion called "work" from
        garment context and the interview floor went off for the length of it."""
        c = _Ctrl()
        c.turn("i've got a job interview on monday")
        before = c.fsm.occasion
        c.turn("i mostly wear workwear", classified_occasion="work")
        assert c.fsm.occasion == before

    def test_the_classifier_may_not_add_a_registry_row(self):
        """The registry is what the A7 completion gate reads. A phantom in it makes her
        close on an occasion the user never raised."""
        c = _Ctrl()
        c.turn("i've got a job interview on monday")
        c.turn("i mostly wear workwear", classified_occasion="work")
        names = [r.name.lower() for r in (c.fsm.in_session_state.get("occasions") or [])]
        assert not any("work" == n for n in names), names


class TestTheFloorSectionRendersOnTurnOne:
    """T3's actual exit criterion. `fsm.occasion` being set is the mechanism; the
    floor section reaching the prompt on the turn the occasion is named is the result.

    A correct opening by luck is not the same result, so this asserts the SECTION is
    present rather than reading the reply.
    """

    @staticmethod
    def _prompt(occasion):
        from prompts.eura_coaching_system import build_coaching_prompt

        return build_coaching_prompt(
            {
                "occasion": occasion,
                "current_state": "idle",
                "modality": "voice",
                "user_name": "Sam",
            }
        )

    def test_a_floor_occasion_renders_the_floor_section(self):
        p = self._prompt("a funeral service on saturday")
        assert "ROOM WITH A DRESS CODE" in p or "OCCASION FLOOR" in p.upper()

    def test_a_bereavement_renders_the_sensitive_section(self):
        p = self._prompt("a funeral service on saturday")
        assert "BEREAVEMENT" in p.upper()

    def test_no_occasion_renders_neither(self):
        """The old turn-1 condition, kept as the control: this is what f2549f27's
        opening turn was actually built from."""
        p = self._prompt(None)
        assert "BEREAVEMENT" not in p.upper()

    def test_a_non_floor_occasion_renders_neither(self):
        p = self._prompt("drinks with friends tonight")
        assert "BEREAVEMENT" not in p.upper()
