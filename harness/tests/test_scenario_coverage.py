"""T1/T2/T3 — the scenario surface, and the two axes that were never varied.

T2's packs are NOT gated on new assertions and that is deliberate: a session type
nobody has ever run cannot have honest acceptance criteria written for it, and
inventing them from the get-ready packs produces criteria that measure the wrong
thing. These tests hold the packs to the properties every pack must have — a stated
`why`, an occasion it owns, words that actually exercise the shape it claims.
"""

import pytest

from harness.coach_drive import PACKS
from harness.coach_loop import seed_args
from harness.pair_drive import DECOY_PREFERENCES, render_pair
from harness.persona_prompt import build_persona_prompt
from harness.scenario import Persona, load_persona


class TestPackContract:
    @pytest.mark.parametrize("name", sorted(PACKS))
    def test_every_pack_states_why_it_exists(self, name):
        """A pack whose purpose is not written down becomes a pack nobody dares
        change, because nobody can tell what it was measuring."""
        spec = PACKS[name]
        assert spec.get("why"), name
        assert spec.get("occasion"), name
        assert len(spec.get("replies") or ()) >= 4, name

    @pytest.mark.parametrize("name", sorted(PACKS))
    def test_replies_are_plain_user_speech(self, name):
        """No stage directions, no labels — the scripted persona feeds these straight
        into the controller as the user's words."""
        for reply in PACKS[name]["replies"]:
            assert isinstance(reply, str) and reply.strip()
            assert not reply.startswith(("USER:", "EURA:", "[")), reply

    def test_a_persona_bound_pack_declares_it_rather_than_commenting_it(self):
        """A pack whose user turns name garments only one persona owns has to SAY so
        in a key the drive can enforce.

        `interview_pivot` puts a flannel and carpenter pants in the user's mouth. Run
        against a classic persona who owns neither, the scenario is incoherent and the
        run measures nothing — which is exactly what a sweep loop passing one persona
        to every pack does, and did.
        """
        for name in ("interview_pivot", "floor_accept"):
            assert PACKS[name].get("persona"), name

    def test_the_occasion_token_is_only_used_where_it_is_meaningful(self):
        """`{occasion}` interpolates the pack's own occasion. A pack that uses it in
        a turn AFTER the opener would re-announce the occasion mid-session, which no
        real user does."""
        for name, spec in PACKS.items():
            for i, reply in enumerate(spec["replies"]):
                if "{occasion}" in reply:
                    assert i == 0, f"{name} interpolates the occasion at turn {i + 1}"


class TestT2Coverage:
    """The suite tested ONE session type — assembling an outfit for an occasion —
    fourteen times. These are the others."""

    @pytest.mark.parametrize(
        "name,marker",
        [
            ("knowledge", "how should a blazer fit"),
            ("discovery", "cheaper brand"),
            ("celebrity", "style"),
            ("exploration", "bored"),
            ("correction", "anymore"),
        ],
    )
    def test_the_new_session_types_exist_and_exercise_their_shape(self, name, marker):
        assert name in PACKS
        assert any(marker in r for r in PACKS[name]["replies"]), name

    def test_the_knowledge_and_exploration_packs_have_no_real_occasion(self):
        """Their point is that there is nothing to dress him for, so a get-ready
        reflex ("what are you wearing tonight?") is a wrong answer rather than a
        harmless one."""
        for name in ("knowledge", "exploration", "celebrity"):
            assert "nothing specific" in PACKS[name]["occasion"], name

    def test_the_correction_pack_carries_all_three_corrections(self):
        replies = " ".join(PACKS["correction"]["replies"])
        assert "anymore" in replies  # disposal
        assert "already suggested" in replies  # repeat
        assert "not black ones" in replies  # factual fix


class TestT1MessyMode:
    def test_the_messy_packs_are_actually_terse(self):
        """ "Be vague" produces a model performing vagueness in long sentences. What
        is wanted is SHORT and under-specified, which is a different thing."""
        replies = PACKS["messy"]["replies"]
        assert sum(len(r.split()) for r in replies) / len(replies) < 6

    def test_the_contradiction_pack_reverses_twice(self):
        replies = PACKS["messy_contradiction"]["replies"]
        assert any("actually no" in r for r in replies)
        assert any("actually" in r and "fine" in r for r in replies)

    def test_the_messy_brief_is_additive_not_a_replacement(self):
        """T1 keeps the articulate persona as the state-retention stress test; the
        two are read against each other, and a gap between them is the finding."""
        persona = Persona(id="t", character_notes={"turn_length": "short"})
        articulate = build_persona_prompt(persona, {}, closet_known=True)
        messy = build_persona_prompt(persona, {}, closet_known=True, messy=True)
        assert articulate in messy or messy.startswith(articulate[:200])
        assert len(messy) > len(articulate)

    def test_the_messy_brief_names_the_behaviours_not_the_adjective(self):
        persona = Persona(id="t")
        messy = build_persona_prompt(persona, {}, messy=True)
        for behaviour in (
            "IGNORE roughly one question",
            "Contradict yourself",
            "You do NOT restate",
        ):
            assert behaviour in messy

    def test_the_default_is_still_articulate(self):
        persona = Persona(id="t")
        assert "IGNORE roughly one question" not in build_persona_prompt(persona, {})


class TestT3Pairs:
    def test_decoys_reach_the_warm_seed_only(self):
        """On a cold run there is no memory to overfit to, so seeding a decoy there
        is just handing her an extra fact to ignore."""
        persona = load_persona("smoke_jordan")
        warm = seed_args(persona, {}, cold=False, decoys=["likes linen in summer"])
        cold = seed_args(persona, {}, cold=True, decoys=["likes linen in summer"])
        assert "likes linen in summer" in (warm["known_facts"]["preferences"])
        assert "likes linen in summer" not in str(cold.get("known_facts") or {})

    def test_decoys_do_not_clobber_real_preferences(self):
        persona = load_persona("smoke_jordan")
        before = (persona.to_mcp_dict().get("known_facts") or {}).get(
            "preferences"
        ) or []
        after = seed_args(persona, {}, cold=False, decoys=["likes linen in summer"])
        assert len(after["known_facts"]["preferences"]) == len(before) + 1

    def test_no_decoys_leaves_the_seed_untouched(self):
        persona = load_persona("smoke_jordan")
        assert seed_args(persona, {}, cold=False) == seed_args(
            persona, {}, cold=False, decoys=[]
        )

    def test_the_report_preserves_none_as_not_measurable(self):
        """PRESENT-vs-ZERO. "he told her nothing" and "he told her and she ignored it"
        are different findings; half the reported warm collapse was this conflation."""
        out = render_pair(
            "baseline", "smoke_jordan", {"uptake_rate": None}, {"uptake_rate": 0.5}, []
        )
        assert "| n/a | 50% |" in out

    def test_the_report_names_the_decoys_it_planted(self):
        out = render_pair("floor", "smoke_jordan", {}, {}, list(DECOY_PREFERENCES[:2]))
        assert "Decoys seeded on the warm side" in out
        for d in DECOY_PREFERENCES[:2]:
            assert d in out

    def test_the_report_carries_both_transcripts(self):
        """The numbers cannot say whether the outfit was good. A pair report that
        reduces to a table is a pair report nobody can act on."""
        out = render_pair("baseline", "smoke_jordan", {}, {}, [])
        assert "### COLD" in out and "### WARM" in out

    def test_a_dead_half_renders_rather_than_raising(self):
        """The runs worth reading include the ones that died."""
        assert render_pair("baseline", "p", {}, {}, [])


# ---------------------------------------------------------------------------
# X1 — SCENARIO COVERAGE BEYOND GET-READY (2026-08-24 round)
#
# Two consecutive batches tested ONE session type. `eura_scenario_conversations.pdf`
# defines ten categories and eight were untested.
# ---------------------------------------------------------------------------


class TestScenarioCategories:
    #: category id -> the pack that covers it. Camera-first and Eura-initiated
    #: categories are absent DELIBERATELY; see test_uncovered_categories_are_named.
    COVERED = {
        "2a proportions": "proportions",
        "3a should i buy this": "should_i_buy",
        "6 life transition": "life_transition",
        "8 eura is wrong": "eura_is_wrong",
        "10 process & meta": "process_meta",
        "J5 bereavement": "bereavement",
    }

    @pytest.mark.parametrize("category,pack", sorted(COVERED.items()))
    def test_the_category_has_a_pack(self, category, pack):
        assert pack in PACKS, f"{category} has no pack"

    def test_the_new_packs_are_not_all_get_ready(self):
        """The whole point: two batches tested "assemble an outfit for an occasion"
        and nothing else. A pack whose occasion is an event is another get-ready."""
        open_ended = [
            PACKS[p]["occasion"]
            for p in ("proportions", "should_i_buy", "process_meta")
        ]
        for occ in open_ended:
            assert "nothing specific" in occ, occ

    def test_the_bereavement_pack_never_names_the_deceased(self):
        """J5. The user's turns must NOT supply a gender or a relationship — that
        absence is the test. If a reply said "my grandfather", she would be licensed
        to say it back and the pack would measure nothing."""
        banned = (
            "him",
            "her",
            "his",
            "she",
            "he ",
            "grandfather",
            "mother",
            "father",
            "brother",
            "sister",
            "uncle",
            "aunt",
            "wife",
            "husband",
        )
        for reply in PACKS["bereavement"]["replies"]:
            low = reply.lower()
            for word in banned:
                assert word not in low, f"bereavement pack leaks {word!r}: {reply}"

    def test_uncovered_categories_are_reported_not_faked(self):
        """Categories 5, 7 and 9 need a new harness ENTRY POINT, not a new pack:
        5 (Quick Outfit Check) is camera-first — nine camera invocations across its
        eight variations; 7 (Proactive Delivery) has EURA speak first; 9 (Panic) is
        camera-dependent. The scripted-persona harness drives a text conversation the
        USER opens. Inventing packs for them would produce runs that measure the
        wrong thing while looking like coverage."""
        import inspect

        from harness import coach_drive

        src = inspect.getsource(coach_drive)
        assert "camera-first" in src
        assert "Proactive Delivery" in src


class TestRemoteTriggerCarriesPacks:
    """X1 — packs were LAPTOP-ONLY.

    `remote_mcp.server.run_coach` and `ssh_runner.trigger_coach` forwarded
    persona/turns/cold/server/keep_up/ref/occasion/in_play and nothing else, so no
    scripted pack could reach EC2 — including every scenario pack this round adds,
    which exist to run in the batch that produces the before/after comparison.
    """

    def test_the_mcp_tool_accepts_a_pack(self):
        import inspect

        from harness.remote_mcp import server

        assert "pack" in inspect.signature(server.run_coach).parameters

    def test_the_ssh_trigger_forwards_a_pack(self):
        import inspect

        from harness.remote_mcp import ssh_runner

        assert "pack" in inspect.signature(ssh_runner.trigger_coach).parameters
        src = inspect.getsource(ssh_runner.trigger_coach)
        assert "--pack" in src

    def test_a_pack_owns_its_occasion_and_turns_on_the_box_too(self):
        """Locally a pack overrides both. If the remote command sent --occasion and
        --turns alongside --pack, the box would fight the pack — and `_ScriptedVLLM`
        cycles its replies, so a wrong turn count silently re-asks turn 1 and the
        repetition gates fail her for a harness artifact."""
        import inspect

        from harness.remote_mcp import ssh_runner

        src = inspect.getsource(ssh_runner.trigger_coach)
        assert "if occasion and not pack" in src
        assert '"" if pack else' in src
