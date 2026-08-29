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


# ---------------------------------------------------------------------------
# C1 — THE PHOTO PACKS (board #27/#28)
# ---------------------------------------------------------------------------


class TestTheOutfitPacksAreNoLongerConfounded:
    """One image appeared in FOUR of the five baseline packs and confounded every cross-run
    finding in the report. Correcting it is the reason C1 exists."""

    OUTFIT = (
        "photo_cold",
        "photo_after_context",
        "photo_two_in_one",
        "photo_then_topic_change",
    )

    def test_no_two_outfit_packs_share_a_photo(self):
        seen: dict[str, str] = {}
        for name in self.OUTFIT:
            for img in PACKS[name]["images"].values():
                assert img not in seen, f"{name} and {seen[img]} both pin {img}"
                seen[img] = name

    def test_photo_then_followup_keeps_its_image(self):
        """Board #28, explicitly: do NOT vary this one. It returns full_body_visible false
        with footwear occluded on 60 of 60 readings where the alternative splits 36/34. The
        determinism IS the instrument and it is the entire point of the pack."""
        assert PACKS["photo_then_followup"]["images"] == {
            1: "mens_casual_military_surplus_casual_outfit_11"
        }

    def test_exactly_one_pack_keeps_the_baseline_photo(self):
        """The deviation, pinned so it is a decision rather than a leftover. If NO pack used
        office_look_18, every comparison against the baseline report would itself be
        cross-image — the confound would be gone and the control with it."""
        holders = [
            n
            for n in self.OUTFIT
            if "mens_casual_office_look_18" in PACKS[n]["images"].values()
        ]
        assert holders == ["photo_cold"]


class TestTheTwoMissingShapesExist:
    def test_the_long_session_puts_the_photo_after_six_text_turns(self):
        """Density under context load and memory contamination have never been tested on a
        photo turn — every other photo pack puts the picture in the first four."""
        pack = PACKS["photo_long_session"]
        first_photo_turn = min(pack["images"])
        assert first_photo_turn >= 7, f"photo lands at turn {first_photo_turn}"

    def test_the_long_session_filler_carries_real_content(self):
        """A long session built from small talk tests length and nothing else. Each turn
        plants something she can later get wrong."""
        replies = PACKS["photo_long_session"]["replies"]
        assert all(len(r.split()) >= 5 for r in replies[:6]), "the filler is small talk"

    def test_the_reversed_pack_shows_the_same_pair_in_the_opposite_order(self):
        """THE WHOLE CONTROL. A genuine comparison names the same photo in both packs; a
        recency heuristic names whichever came second. Different images in the two packs
        would leave the answers non-comparable and settle nothing."""
        fwd = list(PACKS["photo_two_in_one"]["images"].values())
        rev = list(PACKS["photo_reversed_comparison"]["images"].values())
        assert sorted(fwd) == sorted(rev), "not the same pair"
        assert fwd == list(reversed(rev)), "not reversed"

    def test_the_reversed_pack_asks_about_two_features(self):
        """ "Which was better" can be answered by recency alone. Two features force two
        judgements that each have to attach to the right photo."""
        asks = [
            r
            for r in PACKS["photo_reversed_comparison"]["replies"]
            if "which of the two" in r
        ]
        assert asks and " and " in asks[0], asks


class TestEveryPinnedPhotoExists:
    """A4 run trial-crossed-653bf0ee died 24 minutes in because two of its five images were
    not in the pool. The same question is answerable offline, and this is its general form:
    no pack may pin a photo that is not there."""

    def test_no_pack_pins_a_photo_that_is_not_in_its_folder(self):
        import pytest as _pytest

        from harness.remote_mcp import drive_client

        wanted: dict[str, set[str]] = {}
        for spec in PACKS.values():
            if spec.get("images") and spec.get("photo_folder"):
                wanted.setdefault(spec["photo_folder"], set()).update(
                    spec["images"].values()
                )
        assert wanted, "no pack pins a photo — the registry or this test moved"

        missing = []
        for folder, stems in wanted.items():
            try:
                pool = {i["name"] for i in drive_client.list_folder_images(folder)}
            except Exception as e:  # noqa: BLE001
                _pytest.skip(
                    f"no Drive credentials on this machine: {type(e).__name__}: {e}"
                )
            # MATCH THE WAY THE RESOLVER MATCHES, not more loosely (Phase E, 2026-08-29).
            # This used to ask whether any Drive name STARTS WITH the pin. `load_image` --
            # the thing that actually fetches the photo at fire time -- compares
            # `name.rsplit(".", 1)[0]` on both sides. The two disagree on any pin containing
            # a dot: "Screenshot 2026-08-26 at 10.53.28 PM" passes startswith and truncates
            # to "screenshot 2026-08-26 at 10.53" under the resolver, which matches nothing.
            # A green guard therefore shipped a pin that failed at fire time, on turn 1, after
            # the run had been paid for -- which is the whole failure this guard exists to
            # prevent. A guard looser than the thing it guards is not a guard.
            for s in sorted(stems):
                stem = s.lower().rsplit(".", 1)[0]
                if not any(n.lower().rsplit(".", 1)[0] == stem for n in pool):
                    near = sorted(n for n in pool if n.lower().startswith(stem[:20]))
                    missing.append(
                        f"{folder}/{s}" + (f" (near: {near})" if near else "")
                    )
        assert not missing, (
            f"packs pin photos `load_image` cannot resolve: {missing}. A pin whose filename "
            f"contains a dot must carry its extension -- the resolver splits at the LAST dot."
        )


class TestAnUnknownPersonaIsRefusedAtTheDoor:
    """Board #30. run_coach accepted ANY string: a dry run with a name not in the roster
    validated clean — no refusal, no roster, nothing. Same defect the trials carried when it
    burned 80 reps against an unseeded user, still open on the door every pack fires through.

    It is worse here. A wrong name does not fail loudly; it validates, fires, and produces a
    run indistinguishable from the others in the wave, which is a contaminated wave nobody
    can see is contaminated."""

    def test_the_roster_is_read_from_disk_not_listed(self):
        """A hand-written roster is a second copy, and this round has had two go stale."""
        from harness.scenario import PERSONA_DIR, available_personas

        assert available_personas() == sorted(
            p.stem for p in PERSONA_DIR.glob("*.yaml")
        )

    def test_a_real_persona_resolves(self):
        from harness.scenario import available_personas, resolve_persona

        for pid in available_personas():
            assert resolve_persona(pid) == pid

    def test_an_unknown_persona_raises_with_the_roster_in_the_message(self):
        import pytest as _pytest

        from harness.scenario import ScenarioError, available_personas, resolve_persona

        with _pytest.raises(ScenarioError) as e:
            resolve_persona("not_a_real_persona_xyz")
        for pid in available_personas():
            assert pid in str(e.value)

    def test_an_empty_persona_is_refused_rather_than_defaulted(self):
        import pytest as _pytest

        from harness.scenario import ScenarioError, resolve_persona

        with _pytest.raises(ScenarioError):
            resolve_persona("")

    def test_run_coach_refuses_it_before_anything_is_spent(self):
        from harness.remote_mcp import server

        out = server.run_coach(
            persona="not_a_real_persona_xyz", pack="photo_cold", dry_run=True
        )
        assert "error" in out and "roster" in out

    def test_a_validated_persona_reads_differently_from_an_unvalidated_one(self):
        """The trials' lesson applied here: a dry run that would seed correctly and one that
        would not must not look the same."""
        from harness.remote_mcp import server

        out = server.run_coach(persona="smoke_jordan", pack="photo_cold", dry_run=True)
        assert out["would_run"]["persona_in_roster"] is True


class TestRule31HasTwoArmsAndBothCanGoDark:
    """CORRECTED (board #32). I first reported that only the COLOUR arm was blind and that
    the body arm ran everywhere. Wrong on the second half.

    `detect_personal_attribute_claims` guards each arm separately — `if not
    has_color_analysis` and `if not has_body_facts` — and `has_body_facts` reads
    `known_facts.body_notes`, which is exactly where a persona's `identity.body_notes` lands,
    because `profiles._write_known_facts` writes the spec's `identity` block FLAT to
    `users.known_facts`.

    Five of the seven personas seed BOTH, so Rule 3.1 was dark on BOTH ARMS across all five
    non-outfit runs. The `attribute_claims: []` on those runs measured nothing at all.
    """

    @staticmethod
    def _arms(pid):
        from harness.scenario import load_persona

        p = load_persona(pid)
        colour_live = not (p.colors or {}).get("analysis")
        body_live = not ((p.known_facts or {}).get("identity") or {}).get("body_notes")
        return colour_live, body_live

    def test_at_least_two_personas_leave_both_arms_live(self):
        """W4 raises grounding richness and colour is one of its categories, so it pushes her
        toward colour claims at exactly the moment the detector is blind on most of the wave.
        A control that cannot fire on the axis the change is pushing is theatre."""
        from harness.scenario import available_personas

        live = [p for p in available_personas() if all(self._arms(p))]
        assert len(live) >= 2, f"only {live} can fire Rule 3.1 at all"

    def test_the_live_personas_seed_neither_colours_nor_body_notes(self):
        """Both absences are load-bearing. Adding either takes an arm dark again and nothing
        will say so — which is how the 2026-08-24 fifteen-run clean sheet came to be booked
        as a result when it was a dead gate."""
        for pid in ("no_analysis", "colour_live"):
            colour_live, body_live = self._arms(pid)
            assert colour_live, f"{pid} seeds colors.analysis — the colour arm is dark"
            assert body_live, f"{pid} seeds identity.body_notes — the body arm is dark"

    def test_the_body_check_reads_where_the_seed_actually_lands(self):
        """The specific thing I got wrong. `identity.body_notes` is not a nested backwater —
        `_write_known_facts` writes the identity block flat, so it lands exactly where
        `_kf.get("body_notes")` looks."""
        from pathlib import Path

        src = (
            Path(__file__).resolve().parents[2] / "backend" / "eura_mcp" / "profiles.py"
        ).read_text(encoding="utf-8")
        assert "spec known_facts.identity -> flat users.known_facts" in src


class TestTheCameraClauseOfTheBodyGateIsLiveNow:
    """WAS TestTheCameraClauseOfTheBodyGateIsDead, and it is updated rather than deleted because
    the behaviour it pinned was RULED against, not found wrong.

    Its subject was: the third clause of `_has_body_facts` reads `camera_frames_seen` and
    nothing ever set it, so the clause was inert. That was true and it was reported rather than
    fixed, because wiring it takes the body arm of Rule 3.1 dark on every photo turn — a product
    decision, not a cleanup.

    Marcus ruled on 2026-08-28: wire it. Once she has seen him, a claim about how a garment sits
    on his frame is GROUNDED, and that is the point of the clause. The guard that comes with the
    ruling is separate and always live: seeing him does not license a derogatory claim about his
    body. So this test now asserts the opposite property, and asserts the guard exists beside it,
    because a wired clause with no guard is the half of the ruling that would be a regression.
    """

    def _hits(self):
        import subprocess
        from pathlib import Path

        root = Path(__file__).resolve().parents[2] / "backend"
        return (
            subprocess.run(
                ["grep", "-rn", "camera_frames_seen", "--include=*.py", str(root)],
                capture_output=True,
                text=True,
            )
            .stdout.strip()
            .splitlines()
        )

    def test_something_sets_camera_frames_seen_now(self):
        hits = self._hits()
        writes = [
            h
            for h in hits
            if "camera_frames_seen =" in h or "camera_frames_seen +=" in h
        ]
        assert writes, "the clause is inert again — the body arm is live on photo turns"

    def test_the_gate_is_TURN_scoped_not_session_scoped(self):
        """The ruling is dark on PHOTO TURNS, not dark for the rest of the session once a photo
        has landed. `camera_frames_seen` is a session-lifetime counter, so reading IT in the gate
        would take the body arm dark on every later text turn — which is the gap the arm exists
        to close, re-opened by the fix for a different one. The gate reads a per-turn flag."""
        from pathlib import Path

        src = (
            Path(__file__).resolve().parents[2]
            / "backend"
            / "controller"
            / "mira_controller.py"
        ).read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        gate = code[code.index("self._has_body_facts = bool(") :][:400]
        assert "frame_seen_this_turn" in gate
        assert "camera_frames_seen" not in gate, (
            "the gate reads the session-lifetime counter — the arm goes dark for the whole "
            "session after one photo"
        )

    def test_the_flag_clears_when_the_turn_completes(self):
        import sys
        from pathlib import Path as _P

        # This suite takes no backend imports at module level; added locally so the one test
        # that needs the real dataclass can have it, rather than mirroring the lifecycle here.
        sys.path.insert(0, str(_P(__file__).resolve().parents[2] / "backend"))
        from controller.session_state import SessionState

        st = SessionState(user_id="u", session_id="s")
        assert st.frame_seen_this_turn is False
        st.update_frame(b"jpeg")
        assert st.frame_seen_this_turn is True
        st.add_to_history("how does this look", "Sharp.", ["rate_outfit"])
        assert st.frame_seen_this_turn is False, (
            "the arm stays dark after the photo turn ended"
        )

    def test_it_is_counted_at_the_one_writer_both_prod_and_the_sim_reach(self):
        """`update_frame`, for the reason `frame_arrived_at` is written there: a camera fact
        living on the transport is a fact the harness cannot exercise, and this round has
        already booked one result off a gate the sim could not reach."""
        writes = [h for h in self._hits() if "camera_frames_seen +=" in h]
        assert any("session_state.py" in w for w in writes), writes

    def test_the_derogatory_guard_exists_and_is_not_camera_gated(self):
        """The other half of the ruling. Wiring the clause without it would trade an inert
        gate for a licence."""
        from pathlib import Path

        src = (
            Path(__file__).resolve().parents[2]
            / "backend"
            / "controller"
            / "response_rewriter.py"
        ).read_text()
        assert "detect_derogatory_body_claims" in src
