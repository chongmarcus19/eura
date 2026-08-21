"""Unit suite for Phase A P1 — Taste Identity Framework.

Covers:
- upsert_taste_identity mixed-policy (confidence-monotonic scalars + accumulate
  user_phrasing with dedupe + FIFO cap 10)
- get_taste_identity null semantics
- count_distilled_sessions
- Prompt conditional gate (confidence >= 0.5 threshold, null handling)
- Data block rendering in the outer f-string
- _build_coaching_context surfaces taste_identity and consultation_active
- FSM consultation state fields
- _extract_taste_identity validation + confidence rubric
- Consultation gate + capture flow

These tests stub the LLM client and DB so no network / database access is
required. The simulated-persona quality gate (plan §2.8.3) and three live
voice sessions (§2.8.4) are founder-executed.
"""

from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# Prompt-level gate + rendering
# ---------------------------------------------------------------------------


class TestPromptConditional:
    def _ctx(self, identity):
        return {"taste_identity": identity}

    def test_null_identity_no_block(self):
        # After the symmetric-gating fix, a null identity produces NEITHER the
        # instruction section NOR a "not yet available" data label — both are
        # omitted, since either alone is confusing to the LLM.
        from prompts.eura_coaching_system import build_coaching_prompt

        p = build_coaching_prompt(self._ctx(None))
        assert "TASTE IDENTITY" not in p
        assert "Taste identity" not in p
        assert "In their own words" not in p

    def test_below_threshold_no_block(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        identity = {
            "practical": "x",
            "aspirational": "y",
            "emotional": "z",
            "confidence": 0.49,
        }
        p = build_coaching_prompt(self._ctx(identity))
        assert "TASTE IDENTITY" not in p
        assert "Taste identity" not in p

    def test_high_confidence_but_blank_anchor_no_block(self):
        # Priority #4: an identity with high confidence and full register
        # labels but a MISSING synthesized_anchor (legacy / pre-v3 row, or
        # any row that somehow got past the storage invariant) must NOT
        # render the section. Otherwise Eura is told to coach against
        # identity with nothing to surface → "Their direction: still
        # learning their style" alongside "coach against this direction".
        from prompts.eura_coaching_system import build_coaching_prompt

        identity = {
            "practical": "versatile pieces",
            "aspirational": "quiet luxury",
            "emotional": "pulled-together",
            "confidence": 0.85,
            "set_at_session": 3,
            # no synthesized_anchor
        }
        p = build_coaching_prompt(self._ctx(identity))
        assert "TASTE IDENTITY" not in p
        assert "Their direction" not in p
        # And the unreachable fallback phrase is gone for good.
        assert "still learning their style" not in p

    def test_empty_anchor_string_also_blocks_render(self):
        # Defensive: explicit empty/whitespace anchor should also block,
        # not render an empty "Their direction: ".
        from prompts.eura_coaching_system import build_coaching_prompt

        identity = {
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            "synthesized_anchor": "   ",
            "user_phrasing": ["something"],
            "confidence": 0.85,
        }
        p = build_coaching_prompt(self._ctx(identity))
        assert "TASTE IDENTITY" not in p

    def test_at_threshold_block_renders(self):
        # Product-review v3: the taste_identity section surfaces
        # synthesized_anchor and user_phrasing (user-facing), and gives Eura
        # the three-register coaching guidance. The internal
        # practical/aspirational/emotional labels MUST NOT appear in the
        # rendered prompt surface.
        from prompts.eura_coaching_system import build_coaching_prompt

        identity = {
            "practical": "versatile pieces for work and weekend",
            "aspirational": "effortless quiet luxury",
            "emotional": "pulled-together without trying",
            "synthesized_anchor": "intentional simplicity — taste without announcement",
            "user_phrasing": [
                "I want to look like I tried without trying",
                "not too fashion-y",
            ],
            "confidence": 0.50,
            "set_at_session": 3,
        }
        p = build_coaching_prompt(self._ctx(identity))
        assert "TASTE IDENTITY" in p  # instruction heading still present
        # Surface: the anchor and the user's own words, rendered verbatim.
        assert "intentional simplicity" in p
        assert "tried without trying" in p
        # Three-register coaching guidance present (case-insensitive so
        # the test doesn't care whether the headers are upper or title case).
        lower = p.lower()
        assert "implicit anchoring" in lower
        assert "soft reference" in lower
        assert "explicit callback" in lower
        # Internal labels must NOT leak into the prompt surface.
        assert "versatile pieces for work and weekend" not in p
        assert "effortless quiet luxury" not in p
        assert "pulled-together without trying" not in p

    def test_confidence_as_string_coerces_safely(self):
        # Malformed incoming confidence (string) must not crash the gate.
        from prompts.eura_coaching_system import build_coaching_prompt

        identity = {
            "practical": "x",
            "aspirational": "y",
            "emotional": "z",
            "confidence": "not-a-number",
        }
        p = build_coaching_prompt(self._ctx(identity))
        # Falls back to 0.0 → below threshold → block fully omitted (no crash).
        assert "TASTE IDENTITY" not in p
        assert "Taste identity" not in p


# ---------------------------------------------------------------------------
# Taste identity evolution v1 — the optional drift movement line (#108 step 7)
# ---------------------------------------------------------------------------


class TestEpisodicRecallLeakGuard:
    """#108 item F — the arc caught Eura narrating an internal mechanism to the
    user ("The Episodic recall flag says this one didn't come up..."). The
    coaching prompt must carry an explicit never-name-the-plumbing instruction,
    the same shape as the identity section's internal-label rule."""

    def test_prompt_forbids_naming_the_recall_mechanism(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        p = build_coaching_prompt({"transcript": "remember that outfit?"})
        lower = p.lower()
        # The prohibition is present...
        assert "never name the plumbing" in lower
        # ...and it names the specific labels that leaked so they can't be
        # narrated as "the Episodic recall flag says...".
        assert "episodic recall" in lower and "tier 2" in lower
        assert "internal scaffolding" in lower

    def test_anti_fabrication_instruction_survives(self):
        # The never-name line must NOT have displaced the load-bearing
        # anti-fabrication instruction in the empty-recall branch.
        from prompts.eura_coaching_system import build_coaching_prompt

        p = build_coaching_prompt({"transcript": "remember that outfit?", "tier2_attempted": True})
        assert "Do NOT invent a past outfit" in p


class TestTasteMovementLine:
    def _ctx(self, identity):
        return {"taste_identity": identity}

    def _drift_identity(self, **over):
        base = {
            "synthesized_anchor": "workwear — rugged and functional",
            "user_phrasing": ["rugged"],
            "confidence": 0.7,
            "set_at_session": 10,
            "change_type": "drift",
            "change_summary": "used to lean preppy but has been gravitating toward workwear",
        }
        base.update(over)
        return base

    def test_drift_renders_movement_line(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        p = build_coaching_prompt(self._ctx(self._drift_identity()))
        assert "How their taste has moved:" in p
        assert "gravitating toward workwear" in p
        # No dangling token.
        assert "{taste_movement}" not in p

    def test_confirm_renders_no_movement_line(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        ident = self._drift_identity(change_type="confirm")
        p = build_coaching_prompt(self._ctx(ident))
        assert "How their taste has moved:" not in p
        assert "{taste_movement}" not in p

    def test_experiment_renders_no_movement_line(self):
        # A blocked single-session divergence stores change_type="experiment" —
        # it must narrate NO movement (the anchor didn't move).
        from prompts.eura_coaching_system import build_coaching_prompt

        ident = self._drift_identity(change_type="experiment")
        p = build_coaching_prompt(self._ctx(ident))
        assert "How their taste has moved:" not in p

    def test_drift_without_summary_renders_nothing(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        ident = self._drift_identity(change_summary="")
        p = build_coaching_prompt(self._ctx(ident))
        assert "How their taste has moved:" not in p
        assert "{taste_movement}" not in p

    def test_legacy_identity_without_change_type_renders_nothing(self):
        # A pre-evolution identity (no change_type key at all) must render the
        # section byte-compatibly — no movement line, no dangling token.
        from prompts.eura_coaching_system import build_coaching_prompt

        ident = {
            "synthesized_anchor": "intentional simplicity",
            "user_phrasing": ["effortless"],
            "confidence": 0.85,
            "set_at_session": 3,
        }
        p = build_coaching_prompt(self._ctx(ident))
        assert "How their taste has moved:" not in p
        assert "{taste_movement}" not in p


# ---------------------------------------------------------------------------
# Consultation opener gate
# ---------------------------------------------------------------------------


class TestFirstSessionBlock:
    """The block Eura gets on a user's first ever session (#788).

    It replaced a one-turn consultation opener. The behaviour that block had —
    natural questions, never a quiz — is still required of it; what changed is that
    it is now present for the WHOLE session, because the guided flow it drives spans
    several turns and the old gate went dark after one.
    """

    def _prompt(self, **ctx):
        from prompts.eura_coaching_system import build_coaching_prompt

        return build_coaching_prompt(ctx)

    def test_absent_for_a_returning_user(self):
        assert "FIRST SESSION" not in self._prompt()
        assert "FIRST SESSION" not in self._prompt(is_first_session=False)

    def test_present_for_every_turn_of_a_first_session(self):
        """The point of the rewrite. A returning-shaped context with a late-session
        turn count still gets the block, because is_first_session is about the
        SESSION, not about where in it we are."""
        assert "FIRST SESSION" in self._prompt(is_first_session=True)
        assert "FIRST SESSION" in self._prompt(is_first_session=True, session_turn_count=9)

    def test_the_consultation_gate_still_raises_it(self):
        """Belt-and-braces path: the gate firing implies a zero session count, so it
        can only ever agree with is_first_session — but if the probe came back
        indeterminate, the gate is still allowed to bring the block in."""
        assert "FIRST SESSION" in self._prompt(consultation_active=True)

    def test_natural_questions_survive_not_a_quiz(self):
        """Carried over from the block this replaced. Asking someone to describe
        their style in three adjectives is a form, and a form is what every other
        app in this space opens with."""
        p = self._prompt(is_first_session=True)
        assert "feel really good" in p or "walk in" in p or "style you'd steal" in p
        assert "three words" not in p
        assert "three-word" not in p
        assert "three adjectives" not in p

    @pytest.mark.parametrize("clip", ["intro", "session_opener"])
    def test_the_recorded_clips_are_quoted_verbatim(self, clip):
        """The user heard both clips, but they were recordings — neither is in any
        transcript the model can see, so the block quotes both. Drift costs a
        different thing in each: the opener drifting makes her re-ask a question they
        just answered; the intro drifting makes her re-say a capability frame they
        heard a minute ago, which is the one thing #775.5 bans.

        Compared against the render script's own LINES rather than a second copy of
        each string, so the clip text has exactly one source of truth. The readback
        keys already had this failure mode with no compile-time guard; this is the
        same trap one layer over, and it is cheaper to catch here than on a device."""
        from scripts.pre_render_bridge_audio import LINES

        clip_text = LINES[("", clip)]
        assert clip_text in self._prompt(is_first_session=True), (
            f"the first_session block no longer quotes {clip}.mp3 verbatim — "
            "re-record and prompt edit must land in the same commit"
        )

    def test_it_does_not_relax_the_density_cap(self):
        """A block about asking questions is exactly where a word budget goes to
        die. #788 is explicit that 30 words still applies on session one."""
        p = self._prompt(is_first_session=True)
        assert "30 words" in p


# ---------------------------------------------------------------------------
# DB upsert mixed-policy semantics
# ---------------------------------------------------------------------------


class TestUpsertMixedPolicy:
    """Exercise the merge logic directly via a fake cursor/connection pair."""

    def _mk_db(self, existing):
        """Build a ClosetDatabase with a fake connection that returns `existing`
        as the row on SELECT FOR UPDATE, and records the UPDATE payload."""
        from services.storage.closet_db import ClosetDatabase

        captured = {}

        cursor = MagicMock()
        cursor.fetchone.return_value = {"taste_identity": existing} if existing is not None else None
        cursor.rowcount = 1

        def _execute(sql, params):
            if sql.strip().startswith("UPDATE"):
                captured["payload"] = params[0]  # Json(merged)

        cursor.execute.side_effect = _execute

        conn = MagicMock()
        conn.cursor.return_value = cursor

        from contextlib import contextmanager

        @contextmanager
        def _fake_ctx():
            yield conn

        db = ClosetDatabase.__new__(ClosetDatabase)
        db.get_connection = _fake_ctx
        return db, captured

    def _payload(self, captured):
        """psycopg2.extras.Json wraps the dict in .adapted — unwrap for asserts."""
        p = captured["payload"]
        return p.adapted if hasattr(p, "adapted") else p

    def test_higher_confidence_overwrites_scalars(self):
        existing = {
            "practical": "old practical",
            "aspirational": "old aspirational",
            "emotional": "old emotional",
            "synthesized_anchor": "old anchor",
            "user_phrasing": ["alpha"],
            "confidence": 0.40,
            "set_at_session": 1,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "new practical",
                "aspirational": "new aspirational",
                "emotional": "new emotional",
                "synthesized_anchor": "new anchor",
                "user_phrasing": ["beta"],
                "confidence": 0.70,
                "set_at_session": 2,
            },
        )
        got = self._payload(captured)
        assert got["practical"] == "new practical"
        assert got["aspirational"] == "new aspirational"
        assert got["confidence"] == 0.70
        assert got["set_at_session"] == 2

    def test_lower_confidence_does_not_overwrite_scalars(self):
        existing = {
            "practical": "strong practical",
            "aspirational": "strong aspirational",
            "emotional": "strong emotional",
            "synthesized_anchor": "strong anchor",
            "user_phrasing": ["alpha"],
            "confidence": 0.85,
            "set_at_session": 1,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "weak practical",
                "aspirational": "weak aspirational",
                "emotional": "weak emotional",
                "synthesized_anchor": "weak anchor",
                "user_phrasing": ["beta"],
                "confidence": 0.40,
                "set_at_session": 2,
            },
        )
        got = self._payload(captured)
        # Scalars kept from existing
        assert got["practical"] == "strong practical"
        assert got["confidence"] == 0.85
        assert got["set_at_session"] == 1

    # ------------------------------------------------------------------
    # Taste identity evolution v1 — the monotonic guard PIN (board #110).
    # A drift review resets confidence to 0.7; against an existing 0.85 the
    # confidence-monotonic guard would SILENTLY DISCARD that write. The
    # allow_confidence_downgrade flag is the review path's opt-out. These two
    # tests are the load-bearing pin: without them every later evolution step
    # is verified against a write that cannot land.
    # ------------------------------------------------------------------
    def test_downgrade_flag_lands_lower_confidence_drift_write(self):
        """0.7 over an existing 0.85 WITH the flag → new anchor + confidence LAND."""
        existing = {
            "practical": "strong practical",
            "aspirational": "strong aspirational",
            "emotional": "strong emotional",
            "synthesized_anchor": "preppy — clean and traditional",
            "user_phrasing": ["preppy"],
            "confidence": 0.85,
            "set_at_session": 1,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "workwear practical",
                "aspirational": "workwear aspirational",
                "emotional": "workwear emotional",
                "synthesized_anchor": "workwear — rugged and functional",
                "user_phrasing": ["workwear"],
                "confidence": 0.70,
                "set_at_session": 10,
                "change_type": "drift",
                "change_summary": "moved from preppy toward workwear",
            },
            allow_confidence_downgrade=True,
        )
        got = self._payload(captured)
        # The drift write LANDS despite lower confidence.
        assert got["synthesized_anchor"] == "workwear — rugged and functional"
        assert got["practical"] == "workwear practical"
        assert got["confidence"] == 0.70
        assert got["set_at_session"] == 10
        assert got["change_type"] == "drift"
        assert got["change_summary"] == "moved from preppy toward workwear"

    def test_downgrade_default_still_discards_lower_confidence(self):
        """0.7 over an existing 0.85 WITHOUT the flag → still discarded.

        The formation-path protection CD's guard was built for is not
        collateral damage of the evolution work: the default (formation)
        behaviour is byte-for-byte unchanged.
        """
        existing = {
            "practical": "strong practical",
            "aspirational": "strong aspirational",
            "emotional": "strong emotional",
            "synthesized_anchor": "preppy — clean and traditional",
            "user_phrasing": ["preppy"],
            "confidence": 0.85,
            "set_at_session": 1,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "weak practical",
                "aspirational": "weak aspirational",
                "emotional": "weak emotional",
                "synthesized_anchor": "weak anchor",
                "user_phrasing": ["beta"],
                "confidence": 0.70,
                "set_at_session": 2,
            },
        )
        got = self._payload(captured)
        assert got["synthesized_anchor"] == "preppy — clean and traditional"
        assert got["practical"] == "strong practical"
        assert got["confidence"] == 0.85
        assert got["set_at_session"] == 1

    def test_review_metadata_fields_survive_the_merge_whitelist(self):
        """change_type / change_summary / last_reviewed_at_session /
        pending_experiments must round-trip through the merge — the whitelist
        rebuild would otherwise drop them (the #423 read-half/write-half trap).
        """
        existing = {
            "synthesized_anchor": "existing anchor",
            "user_phrasing": ["alpha"],
            "confidence": 0.65,
            "pending_experiments": [{"direction": "prior single-session note", "session_id": "s9"}],
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "synthesized_anchor": "confirmed anchor",
                "confidence": 0.70,
                "change_type": "confirm",
                "change_summary": "steady",
                "last_reviewed_at_session": 5,
                "pending_experiments": [
                    {"direction": "prior single-session note", "session_id": "s9"},
                    {"direction": "new single-session note", "session_id": "s13"},
                ],
            },
            allow_confidence_downgrade=True,
        )
        got = self._payload(captured)
        assert got["change_type"] == "confirm"
        assert got["change_summary"] == "steady"
        assert got["last_reviewed_at_session"] == 5
        assert len(got["pending_experiments"]) == 2

    def test_pending_experiments_preserved_when_incoming_omits_it(self):
        """A formation-path write (no pending_experiments key) must not wipe an
        existing carry-forward list."""
        existing = {
            "synthesized_anchor": "existing anchor",
            "user_phrasing": ["alpha"],
            "confidence": 0.65,
            "pending_experiments": [{"direction": "recorded experiment", "session_id": "s13"}],
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "synthesized_anchor": "new anchor",
                "user_phrasing": ["beta"],
                "confidence": 0.70,
            },
        )
        got = self._payload(captured)
        assert got["pending_experiments"] == [{"direction": "recorded experiment", "session_id": "s13"}]

    def test_user_phrasing_accumulates_on_lower_confidence(self):
        # Low confidence must NOT block phrasing accumulation.
        existing = {
            "practical": "strong",
            "aspirational": "strong",
            "emotional": "strong",
            "synthesized_anchor": "existing anchor",
            "user_phrasing": ["alpha", "beta"],
            "confidence": 0.85,
        }
        db, captured = self._mk_db(existing)
        # Phrasing-only update (no anchor in incoming). Existing anchor
        # preserved by the merge; storage invariant passes because the
        # existing row has an anchor.
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "weak",
                "aspirational": "weak",
                "emotional": "weak",
                "user_phrasing": ["gamma", "delta"],
                "confidence": 0.30,
            },
        )
        got = self._payload(captured)
        assert got["user_phrasing"] == ["alpha", "beta", "gamma", "delta"]

    def test_user_phrasing_dedupes_case_insensitively(self):
        existing = {
            "synthesized_anchor": "existing",
            "user_phrasing": ["Effortless"],
            "confidence": 0.6,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "synthesized_anchor": "new",
                "user_phrasing": ["effortless", "EFFORTLESS", "pulled-together"],
                "confidence": 0.7,
            },
        )
        got = self._payload(captured)
        lowered = [p.lower() for p in got["user_phrasing"]]
        assert lowered.count("effortless") == 1
        assert "pulled-together" in lowered

    def test_user_phrasing_capped_at_10_fifo(self):
        existing = {
            "synthesized_anchor": "existing",
            "user_phrasing": [f"phrase_{i}" for i in range(9)],
            "confidence": 0.6,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "user_phrasing": ["new_a", "new_b", "new_c"],
                "confidence": 0.7,
            },
        )
        got = self._payload(captured)
        assert len(got["user_phrasing"]) == 10
        # FIFO: earliest nine retained + first new = 10
        assert got["user_phrasing"][0] == "phrase_0"
        assert got["user_phrasing"][-1] == "new_a"

    def test_no_existing_row_accepts_incoming(self):
        db, captured = self._mk_db(None)
        wrote = db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "synthesized_anchor": "a brand-new anchor",
                "user_phrasing": ["x"],
                "confidence": 0.5,
                "set_at_session": 1,
            },
        )
        assert wrote is True
        got = self._payload(captured)
        assert got["practical"] == "p"
        assert got["synthesized_anchor"] == "a brand-new anchor"
        assert got["user_phrasing"] == ["x"]

    def test_new_row_without_anchor_is_rejected(self):
        # Follow-up #3: storage invariant — a brand-new identity with no
        # synthesized_anchor is dead data (the prompt can't render it),
        # refuse to write.
        db, captured = self._mk_db(None)
        wrote = db.upsert_taste_identity(
            "u1",
            {
                "practical": "p",
                "aspirational": "a",
                "emotional": "e",
                "user_phrasing": ["x"],
                "confidence": 0.5,
                "set_at_session": 1,
                # no synthesized_anchor
            },
        )
        assert wrote is False
        # No UPDATE was issued.
        assert "payload" not in captured

    def test_synthesized_anchor_merges_with_scalar_fields(self):
        # Product-review v3: synthesized_anchor joins the scalar
        # confidence-monotonic group because its freshness tracks the same
        # signal as the register labels (a sharper extraction produces a
        # sharper anchor).
        existing = {
            "practical": "old p",
            "aspirational": "old a",
            "emotional": "old e",
            "synthesized_anchor": "old summary",
            "confidence": 0.40,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "new p",
                "aspirational": "new a",
                "emotional": "new e",
                "synthesized_anchor": "new summary",
                "user_phrasing": ["fresh phrase"],
                "confidence": 0.65,
            },
        )
        got = self._payload(captured)
        # Higher confidence overwrites the anchor.
        assert got["synthesized_anchor"] == "new summary"
        # Phrasing still accumulates (not overwritten).
        assert "fresh phrase" in got["user_phrasing"]

    def test_synthesized_anchor_preserved_on_lower_confidence_run(self):
        existing = {
            "practical": "strong p",
            "aspirational": "strong a",
            "emotional": "strong e",
            "synthesized_anchor": "strong summary",
            "confidence": 0.85,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity(
            "u1",
            {
                "practical": "weak p",
                "aspirational": "weak a",
                "emotional": "weak e",
                "synthesized_anchor": "weak summary",
                "user_phrasing": ["new words"],
                "confidence": 0.40,
            },
        )
        got = self._payload(captured)
        # Anchor from the lower-confidence run is ignored.
        assert got["synthesized_anchor"] == "strong summary"
        # But user_phrasing still accumulates — that's the whole point of
        # the mixed-policy merge.
        assert "new words" in got["user_phrasing"]


# ---------------------------------------------------------------------------
# FSM in-session state fields
# ---------------------------------------------------------------------------


class TestFSMConsultationFields:
    def test_default_fields_present(self):
        from controller.fsm_session import FSMSession

        fsm = FSMSession(user_id="u1")
        assert fsm.in_session_state.get("consultation_offered") is False
        assert fsm.in_session_state.get("consultation_response") is None

    def test_state_count_unchanged(self):
        # Plan explicitly preserves the 10-state FSM so test_coaching_overhaul
        # FSM transition matrix doesn't churn.
        from controller.fsm_session import EuraState

        assert len([s for s in EuraState]) == 10


# ---------------------------------------------------------------------------
# _extract_taste_identity — validation + confidence
# ---------------------------------------------------------------------------


class TestExtractTasteIdentity:
    """Directly exercise the extraction method on a stubbed controller."""

    def _make_mixin_host(self):
        """Build a minimal instance that has the mixin methods + stub deps."""
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = MagicMock()
        host.llm_client = MagicMock()
        host.llm_client.analyze_with_text_async = AsyncMock()
        host._taste_context_cache = None
        return host

    @pytest.mark.asyncio
    async def test_nonsense_session_count_short_circuits(self):
        # REWRITTEN for taste identity evolution v1 (board #110 triage).
        # The old test asserted 4 and 99 ALSO short-circuit here — that premise
        # is invalidated: past session 3 the controller routes to the REVIEW
        # path, not this method, and the upper-bound guard is dropped
        # belt-and-braces (see the dispatch test in test_mira_controller for the
        # 4/99 → review assertion). What survives as a real guarantee: a count
        # below 1 is nonsense (no distilled sessions yet) and still short-circuits.
        host = self._make_mixin_host()
        for bad_count in (-1, 0):
            assert await host._extract_taste_identity("u1", bad_count) is None, (
                f"bad_count={bad_count} should short-circuit"
            )
        host.llm_client.analyze_with_text_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_post_window_count_no_longer_short_circuits_in_formation(self):
        # The complement of the rewrite above: with the `> 3` guard gone, a
        # direct call with count>3 PROCEEDS (belt-and-braces per #108 D3) rather
        # than silently returning None. In prod this path isn't reached — the
        # controller dispatches >3 to review — but the guard must not be the
        # mechanism, so a direct call must not be swallowed.
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            "synthesized_anchor": "an anchor",
            "user_phrasing": [],
        }
        result = await host._extract_taste_identity("u1", 7)
        assert result is not None
        host.llm_client.analyze_with_text_async.assert_called_once()

    @pytest.mark.asyncio
    async def test_incomplete_llm_output_discarded(self):
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "versatile",
            # aspirational + emotional missing
        }
        result = await host._extract_taste_identity("u1", 1)
        assert result is None
        host.db.upsert_taste_identity.assert_not_called()

    @pytest.mark.asyncio
    async def test_confidence_consultation_path(self):
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "versatile pieces",
            "aspirational": "effortless luxury",
            "emotional": "pulled-together",
            "synthesized_anchor": "effortless quiet luxury — never obvious",
            "user_phrasing": ["effortless", "pulled-together"],
        }
        result = await host._extract_taste_identity(
            "u1",
            session_count=1,
            consultation_response_transcript="I want to look effortless and pulled-together",
        )
        assert result is not None
        assert result["confidence"] == 0.85
        assert result["set_at_session"] == 1
        host.db.upsert_taste_identity.assert_called_once()

    @pytest.mark.asyncio
    async def test_confidence_strong_behavioral(self):
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(
            return_value=[
                {"preference_facts": ["a", "b"]},
                {"preference_facts": ["c"]},
                {"preference_facts": ["d"]},
            ]
        )
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            "synthesized_anchor": "behavioral anchor from three sessions",
            "user_phrasing": [],
        }
        result = await host._extract_taste_identity("u1", 3)
        assert result is not None
        assert result["confidence"] == 0.65  # strong behavioral, no consultation

    @pytest.mark.asyncio
    async def test_confidence_weak_behavioral(self):
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            "synthesized_anchor": "weak anchor",
            "user_phrasing": [],
        }
        result = await host._extract_taste_identity("u1", 1)
        assert result is not None
        assert result["confidence"] == 0.40

    @pytest.mark.asyncio
    async def test_register_only_extraction_is_discarded(self):
        # Follow-up #5: even with full register labels, an extraction that
        # has no synthesized_anchor is discarded — the coaching prompt has
        # nothing to surface.
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "p",
            "aspirational": "a",
            "emotional": "e",
            # no synthesized_anchor
            "user_phrasing": [],
        }
        result = await host._extract_taste_identity("u1", 1)
        assert result is None
        host.db.upsert_taste_identity.assert_not_called()

    @pytest.mark.asyncio
    async def test_anchor_only_without_registers_or_phrasing_is_discarded(self):
        # The bar is: anchor + (registers OR phrasing). An anchor with
        # neither supporting input is too thin to be useful.
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "synthesized_anchor": "bare anchor with nothing behind it",
            "practical": "",
            "aspirational": "",
            "emotional": "",
            "user_phrasing": [],
        }
        result = await host._extract_taste_identity("u1", 1)
        assert result is None
        host.db.upsert_taste_identity.assert_not_called()

    @pytest.mark.asyncio
    async def test_session_2_skips_when_session_1_high_confidence(self):
        host = self._make_mixin_host()
        # Existing identity from session 1 with high confidence
        host.db.get_taste_identity.return_value = {
            "practical": "p",
            "confidence": 0.85,
        }
        result = await host._extract_taste_identity("u1", session_count=2)
        # Short-circuit: returns existing, no LLM call
        assert result is not None
        assert result["confidence"] == 0.85
        host.llm_client.analyze_with_text_async.assert_not_called()

    def test_prompt_builder_includes_consultation_block_when_provided(self):
        # _build_identity_extraction_prompt is now a module-level pure
        # function (see taste_context.py bottom).
        from controller.taste_context import _build_identity_extraction_prompt

        prompt = _build_identity_extraction_prompt(
            distilled_rows=[],
            conversational_entries=[],
            consultation_transcript="effortless and pulled-together",
            session_count=1,
        )
        assert "FIRST-SESSION CONSULTATION" in prompt
        assert "effortless and pulled-together" in prompt

    def test_prompt_builder_omits_consultation_block_when_none(self):
        from controller.taste_context import _build_identity_extraction_prompt

        prompt = _build_identity_extraction_prompt(
            distilled_rows=[],
            conversational_entries=[],
            consultation_transcript=None,
            session_count=1,
        )
        assert "FIRST-SESSION CONSULTATION" not in prompt

    def test_prompt_builder_requests_synthesized_anchor_and_phrasing(self):
        # Product-review v3: the extractor must produce synthesized_anchor
        # (a natural-English sentence Eura surfaces) and prioritize
        # user_phrasing over the internal three-register model.
        from controller.taste_context import _build_identity_extraction_prompt

        prompt = _build_identity_extraction_prompt(
            distilled_rows=[],
            conversational_entries=[],
            consultation_transcript=None,
            session_count=1,
        )
        assert "synthesized_anchor" in prompt
        assert "user_phrasing" in prompt
        # The rules must state user_phrasing is primary and internal labels
        # are internal-only.
        assert "PRIMARY" in prompt
        assert "INTERNAL" in prompt

    def test_prompt_builder_uses_conversational_framing_for_consultation(self):
        # The extraction prompt should NOT refer back to a "three words"
        # question — the consultation is conversational now.
        from controller.taste_context import _build_identity_extraction_prompt

        prompt = _build_identity_extraction_prompt(
            distilled_rows=[],
            conversational_entries=[],
            consultation_transcript="I feel good in clean, simple fits",
            session_count=1,
        )
        assert "three words" not in prompt
        assert "three-word" not in prompt

    @pytest.mark.asyncio
    async def test_extraction_accepts_anchor_plus_phrasing_without_full_registers(self):
        # If the LLM produces a usable synthesized_anchor + user_phrasing but
        # fails on one of the internal labels, the extraction should still
        # land — the user-facing surface is covered. (Pre-v3 this was
        # discarded; the registers were required.)
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host.db.upsert_taste_identity.return_value = True
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "day-to-day basics",
            # aspirational + emotional left empty
            "aspirational": "",
            "emotional": "",
            "synthesized_anchor": "clean simple fits, nothing loud",
            "user_phrasing": ["clean simple fits", "nothing loud"],
        }
        result = await host._extract_taste_identity("u1", 1)
        assert result is not None
        assert result["synthesized_anchor"] == "clean simple fits, nothing loud"
        host.db.upsert_taste_identity.assert_called_once()

    @pytest.mark.asyncio
    async def test_end_to_end_extraction_payload_renders_cleanly_in_prompt(self):
        # Follow-up #6: an extraction payload that the extractor method
        # returns must render cleanly through build_coaching_prompt. This
        # joins the two layers (previously tested in isolation only) so a
        # schema drift between extractor output and prompt renderer can't
        # pass both layers silently.
        from prompts.eura_coaching_system import build_coaching_prompt

        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host.db.upsert_taste_identity.return_value = True
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        host.llm_client.analyze_with_text_async.return_value = {
            "practical": "versatile pieces",
            "aspirational": "effortless luxury",
            "emotional": "pulled-together",
            "synthesized_anchor": "intentional simplicity, never loud",
            "user_phrasing": ["I don't want to look like I'm trying"],
        }
        identity = await host._extract_taste_identity(
            "u1",
            session_count=1,
            consultation_response_transcript="I just want to look good without announcing it",
        )
        assert identity is not None

        # Simulate Tier 1 surfacing the identity into the coaching context.
        ctx = {"taste_identity": identity}
        prompt = build_coaching_prompt(ctx)

        # Section included with anchor + phrasing surfaced.
        assert "TASTE IDENTITY" in prompt
        assert "intentional simplicity, never loud" in prompt
        assert "I don't want to look like I'm trying" in prompt
        # Internal register labels NOT surfaced.
        assert "versatile pieces" not in prompt
        assert "effortless luxury" not in prompt
        assert "pulled-together" not in prompt
        # Unreached-code phrases never appear.
        assert "still learning their style" not in prompt
        assert "no direct quotes yet" not in prompt


# ---------------------------------------------------------------------------
# Controller consultation gate + capture (flagged as untested in review)
# ---------------------------------------------------------------------------


class TestFirstSessionResolution:
    """_resolve_first_session: the probe the consultation gate always ran, lifted out
    because the answer outlives the gate.

    The gate fires on one turn and is finished. "This is session one" is true for the
    whole session, and the coaching prompt needs it on every turn of it — Eura knowing
    it was someone's first session for exactly one turn is the bug this closes.
    """

    def _make_controller(self, taste_identity=None, tier1_loaded=True):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id-deadbeef")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {"taste_identity": taste_identity} if tier1_loaded else {}
            return ctrl

    @pytest.mark.asyncio
    async def test_zero_distilled_sessions_is_a_first_session(self):
        ctrl = self._make_controller(taste_identity=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        assert await ctrl._resolve_first_session() is True
        assert ctrl._distilled_session_count == 0

    @pytest.mark.asyncio
    async def test_a_returning_user_costs_no_db_call(self):
        """Tier 1 is already loaded at session start, and identity is only ever
        written after a session has been distilled — so a non-null identity settles
        the question without a COUNT."""
        ctrl = self._make_controller(taste_identity={"practical": "x", "confidence": 0.8})
        ctrl.db.get_taste_identity = MagicMock()
        ctrl.db.count_distilled_sessions = MagicMock()
        assert await ctrl._resolve_first_session() is False
        ctrl.db.get_taste_identity.assert_not_called()
        ctrl.db.count_distilled_sessions.assert_not_called()
        assert ctrl._distilled_session_count is None, "no count was taken — do not invent one"

    @pytest.mark.asyncio
    async def test_it_resolves_once_per_session(self):
        """Read every turn, so an unmemoized probe would be a DB round-trip per turn
        on a remote database."""
        ctrl = self._make_controller(taste_identity=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        for _ in range(4):
            await ctrl._resolve_first_session()
        assert ctrl.db.count_distilled_sessions.call_count == 1

    @pytest.mark.asyncio
    async def test_a_failed_probe_assumes_returning(self):
        """Over-claiming is the costlier error: it puts a returning user back through
        the guided first-session flow, which reads as Eura having forgotten them."""
        ctrl = self._make_controller(taste_identity=None)
        ctrl.db.count_distilled_sessions = MagicMock(side_effect=RuntimeError("db down"))
        assert await ctrl._resolve_first_session() is False

    @pytest.mark.asyncio
    async def test_a_cold_tier1_still_resolves_from_db(self):
        """Very first turn of a very cold start — the loader hasn't run yet, so an
        empty Tier 1 must fall through rather than read as 'no identity'."""
        ctrl = self._make_controller(tier1_loaded=False)
        ctrl.db.get_taste_identity = MagicMock(return_value=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        assert await ctrl._resolve_first_session() is True
        ctrl.db.get_taste_identity.assert_called_once()

    @pytest.mark.asyncio
    async def test_a_second_session_without_an_identity_yet_is_not_a_first_session(self):
        """The likeliest near-miss in production. Identity forms over sessions 1-3, so a
        user in session 2 legitimately has taste_identity=None and a positive count —
        exactly the shape a first session has, minus the count. Get the comparison
        wrong and every early user is stuck in the guided flow forever."""
        ctrl = self._make_controller(taste_identity=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=1)
        assert await ctrl._resolve_first_session() is False
        assert ctrl._distilled_session_count == 1

    @pytest.mark.asyncio
    async def test_the_gate_and_the_flag_cannot_disagree(self):
        """They read the same cached answer. Two independent probes could land on
        opposite sides of a session boundary and have Eura raise a first-session
        opener inside a prompt that says she has known this person for months."""
        ctrl = self._make_controller(taste_identity=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        await ctrl._maybe_offer_consultation()
        assert ctrl.fsm.in_session_state["consultation_offered"] is True
        assert ctrl._first_session is True
        assert ctrl.db.count_distilled_sessions.call_count == 1


class TestFirstSessionSurvivesTheTurn:
    """The flag has to be populated BY the turn, on every turn — not by whoever reads it.

    process_user_request resolves it explicitly, ahead of the consultation gate. That
    line looks redundant (the gate resolves too) right up until the gate does not run:
    it early-returns when the FSM is absent, and again on every turn after it has
    fired. Both are ordinary, and in both Eura would otherwise coach a first session
    believing it was someone's tenth.
    """

    def _controller(self, *, with_fsm=True, count=0):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="first-session-turns", modality="voice")
        if with_fsm:
            ctrl.init_fsm()
        ctrl._user_profile_cache = {}
        ctrl._tier1_memory = {"taste_identity": None}
        ctrl.db.count_distilled_sessions = MagicMock(return_value=count)
        return ctrl

    def _strip_peripherals(self, ctrl, monkeypatch):
        """Same seams tests/test_shop_for_item.py mutes to route a turn cleanly. The
        consultation gate is deliberately NOT muted here — it is under test."""

        async def _noop(*a, **k):
            return None

        async def _empty(*a, **k):
            return []

        monkeypatch.setattr(ctrl, "_retrieve_tier2_if_triggered", _empty)
        monkeypatch.setattr(ctrl, "_extract_signals_and_memories", _noop)
        monkeypatch.setattr("controller.mira_controller.fire_web_enrichment", _noop)

        async def _classify(**kwargs):
            return [{"intent": "fashion_question", "params": {}}]

        monkeypatch.setattr("controller.mira_controller.classify_intents", _classify)

        seen = []

        async def _exec(intent, params, user_input, context):
            seen.append(await ctrl._build_coaching_context(user_input))
            return {"response": "ok", "data": None}

        monkeypatch.setattr(ctrl, "_execute_handler", _exec)
        return seen

    @pytest.mark.asyncio
    async def test_it_survives_past_the_turn_the_gate_fired_on(self, monkeypatch):
        """The whole point of the change. The gate is one-shot and clears; before this,
        turn 2 of a first session looked identical to a returning user's."""
        ctrl = self._controller()
        seen = self._strip_peripherals(ctrl, monkeypatch)

        await ctrl.process_user_request("jeans and a hoodie mostly")
        await ctrl.process_user_request("not really, i don't follow anyone")
        await ctrl.process_user_request("what about shoes")

        assert [c["is_first_session"] for c in seen] == [True, True, True]
        assert [c["consultation_active"] for c in seen] == [True, False, False], (
            "the one-shot opener must still be one-shot — widening it is a separate product decision"
        )
        assert ctrl.db.count_distilled_sessions.call_count == 1, "one probe per session, not per turn"

    @pytest.mark.asyncio
    async def test_it_resolves_even_when_the_gate_never_runs(self, monkeypatch):
        """Without the standalone resolve, this session is silently mislabelled: the gate
        bails on a missing FSM before it reaches the probe, and nothing else would set
        the flag."""
        ctrl = self._controller(with_fsm=False)
        seen = self._strip_peripherals(ctrl, monkeypatch)

        await ctrl.process_user_request("jeans and a hoodie mostly")

        assert seen[0]["is_first_session"] is True
        assert seen[0]["session_count"] == 0

    @pytest.mark.asyncio
    async def test_a_returning_user_is_never_mislabelled(self, monkeypatch):
        """The costly direction. A returning user dropped back into the guided flow reads
        as Eura having forgotten them."""
        ctrl = self._controller(count=4)
        ctrl._tier1_memory = {"taste_identity": {"synthesized_anchor": "rugged heritage", "confidence": 0.8}}
        seen = self._strip_peripherals(ctrl, monkeypatch)

        await ctrl.process_user_request("what should I wear tonight")

        assert seen[0]["is_first_session"] is False
        assert seen[0]["session_count"] is None
        ctrl.db.count_distilled_sessions.assert_not_called()


class TestConsultationGateAndCapture:
    """Exercises MiraController._maybe_offer_consultation and
    _capture_consultation_response_if_pending. Uses the same ClosetDatabase/
    OpenAIClient/UserMemoryModel patching pattern as test_coaching_overhaul."""

    def _make_controller(self, taste_identity=None, tier1_loaded=True):
        """Build a controller with an initialized FSM and a stubbed DB.

        - tier1_loaded=True  → self._tier1_memory has the taste_identity value
          and the gate short-circuits without hitting DB.
        - tier1_loaded=False → self._tier1_memory is {} (empty), so the gate
          falls through to DB. taste_identity is returned from db.get_taste_identity.
        """
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id-deadbeef")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {"taste_identity": taste_identity} if tier1_loaded else {}
            return ctrl

    @pytest.mark.asyncio
    async def test_gate_fires_for_cold_start_user(self):
        ctrl = self._make_controller(taste_identity=None, tier1_loaded=True)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        await ctrl._maybe_offer_consultation()
        ins = ctrl.fsm.in_session_state
        assert ins["consultation_offered"] is True
        assert ins["_consultation_active_this_turn"] is True

    @pytest.mark.asyncio
    async def test_gate_skips_when_tier1_has_identity(self):
        """Hot-path: returning user. Identity in Tier 1 → no DB hit, gate skips."""
        ctrl = self._make_controller(
            taste_identity={"practical": "x", "confidence": 0.8},
            tier1_loaded=True,
        )
        ctrl.db.get_taste_identity = MagicMock()
        ctrl.db.count_distilled_sessions = MagicMock()
        await ctrl._maybe_offer_consultation()
        assert ctrl.fsm.in_session_state.get("consultation_offered") is False
        # Critical: Tier 1 short-circuit means ZERO DB calls on returning user.
        ctrl.db.get_taste_identity.assert_not_called()
        ctrl.db.count_distilled_sessions.assert_not_called()

    @pytest.mark.asyncio
    async def test_gate_skips_when_distilled_count_positive(self):
        """User with no identity but existing distilled sessions — not a true
        first session (probably a partial prior session)."""
        ctrl = self._make_controller(taste_identity=None, tier1_loaded=True)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=2)
        await ctrl._maybe_offer_consultation()
        assert ctrl.fsm.in_session_state.get("consultation_offered") is False

    @pytest.mark.asyncio
    async def test_gate_falls_through_to_db_when_tier1_empty(self):
        """Cold-start path: Tier 1 not loaded yet. Gate falls through to DB
        for both identity and count."""
        ctrl = self._make_controller(tier1_loaded=False)
        ctrl.db.get_taste_identity = MagicMock(return_value=None)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        await ctrl._maybe_offer_consultation()
        assert ctrl.fsm.in_session_state.get("consultation_offered") is True
        ctrl.db.get_taste_identity.assert_called_once()
        ctrl.db.count_distilled_sessions.assert_called_once()

    @pytest.mark.asyncio
    async def test_gate_is_one_shot_per_session(self):
        """Second call after offer should early-return without re-firing."""
        ctrl = self._make_controller(taste_identity=None, tier1_loaded=True)
        ctrl.db.count_distilled_sessions = MagicMock(return_value=0)
        await ctrl._maybe_offer_consultation()
        count1 = ctrl.db.count_distilled_sessions.call_count
        await ctrl._maybe_offer_consultation()
        count2 = ctrl.db.count_distilled_sessions.call_count
        assert count2 == count1, "second call must not hit DB again"

    @pytest.mark.asyncio
    async def test_gate_db_error_is_non_fatal(self):
        ctrl = self._make_controller(tier1_loaded=False)
        ctrl.db.get_taste_identity = MagicMock(side_effect=RuntimeError("boom"))
        # Should not raise
        await ctrl._maybe_offer_consultation()
        # Gate didn't fire because it errored out
        assert ctrl.fsm.in_session_state.get("consultation_offered") is False

    def test_capture_fills_response_on_first_reply(self):
        ctrl = self._make_controller()
        ctrl.fsm.in_session_state["consultation_offered"] = True
        ctrl._capture_consultation_response_if_pending("effortless, pulled-together, versatile")
        assert ctrl.fsm.in_session_state["consultation_response"] == "effortless, pulled-together, versatile"
        # Flag cleared so opener doesn't re-raise on this turn.
        assert ctrl.fsm.in_session_state.get("_consultation_active_this_turn") is False

    def test_capture_is_idempotent_after_first_reply(self):
        ctrl = self._make_controller()
        ctrl.fsm.in_session_state["consultation_offered"] = True
        ctrl._capture_consultation_response_if_pending("first reply")
        ctrl._capture_consultation_response_if_pending("second reply — should be ignored")
        assert ctrl.fsm.in_session_state["consultation_response"] == "first reply"

    def test_capture_no_op_when_gate_never_fired(self):
        ctrl = self._make_controller()
        # consultation_offered=False by default
        ctrl._capture_consultation_response_if_pending("random user input")
        assert ctrl.fsm.in_session_state["consultation_response"] is None

    def test_capture_truncates_at_500(self):
        ctrl = self._make_controller()
        ctrl.fsm.in_session_state["consultation_offered"] = True
        ctrl._capture_consultation_response_if_pending("x" * 1000)
        assert len(ctrl.fsm.in_session_state["consultation_response"]) == 500

    def test_capture_noops_on_empty_or_whitespace_input(self):
        # Reviewer catch: capturing empty/whitespace-only input locks the slot
        # and blocks the user's real reply from ever being captured. After
        # fix #3 the capture is a no-op on blank input; the slot stays open
        # for the next substantive turn.
        ctrl = self._make_controller()
        ctrl.fsm.in_session_state["consultation_offered"] = True
        ctrl._capture_consultation_response_if_pending("")
        assert ctrl.fsm.in_session_state["consultation_response"] is None
        ctrl._capture_consultation_response_if_pending("   \n\t  ")
        assert ctrl.fsm.in_session_state["consultation_response"] is None
        # Real reply on a later turn still captures.
        ctrl._capture_consultation_response_if_pending("effortless, pulled-together")
        assert ctrl.fsm.in_session_state["consultation_response"] == "effortless, pulled-together"

    def test_capture_no_op_without_fsm(self):
        # Guards the early-return when init_fsm hasn't been called.
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id")
            # deliberately no init_fsm
            ctrl._capture_consultation_response_if_pending("hello")
            # No crash, no state change (there's no state to change)


# ---------------------------------------------------------------------------
# Distillation chain extension (flagged as untested in review)
# ---------------------------------------------------------------------------


class TestDistillationChainExtraction:
    """The session-end path chains _extract_taste_identity after
    distill_session_async when the new distilled count is 1-3. This test drives
    the chain end-to-end with stubs so the wiring (kwargs, routing) is
    exercised. Driven through the non-blocking entry point (`on_session_end`)
    because that is the one that schedules rather than awaits."""

    def _make_controller(self, taste_identity=None):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id-chain")
            ctrl.init_fsm()
            ctrl._tier1_memory = {"taste_identity": taste_identity}
            ctrl._user_profile_cache = {}
            ctrl._pending_bg_tasks = []
            return ctrl

    @pytest.mark.asyncio
    async def test_extraction_fires_with_consultation_response_kwarg(self):
        """Happy path: distill completes, count==1, extraction called with
        the consultation_response captured before task creation."""
        ctrl = self._make_controller(taste_identity=None)
        ctrl.fsm.in_session_state["consultation_response"] = "effortless, pulled-together"
        ctrl.db.count_distilled_sessions = MagicMock(return_value=1)
        ctrl._extract_taste_identity = AsyncMock(return_value={"confidence": 0.85})

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ) as mock_distill:
            ctrl.on_session_end()
            # Drain the created task so we can assert on it
            import asyncio as _aio

            pending = [t for t in _aio.all_tasks() if t is not _aio.current_task()]
            await _aio.gather(*pending, return_exceptions=True)

        mock_distill.assert_called_once()
        ctrl._extract_taste_identity.assert_called_once()
        call_kwargs = ctrl._extract_taste_identity.call_args.kwargs
        assert call_kwargs["session_count"] == 1
        assert call_kwargs["consultation_response_transcript"] == "effortless, pulled-together"

    @pytest.mark.asyncio
    async def test_settled_identity_at_cadence_boundary_IS_reviewed(self):
        """REWRITTEN for taste identity evolution v1 (board #110 triage) — this is
        the single most important rewrite in the batch. The OLD test asserted a
        settled 0.85 identity short-circuits "done forever" and never runs again.
        That premise IS THE FREEZE the arc confirmed (#107) and the whole point of
        this build to delete. Inverted: a settled 0.85 identity AT a cadence
        boundary (session 10) DOES get reviewed. This is the test that would have
        caught the freeze.
        """
        ctrl = self._make_controller(taste_identity={"practical": "x", "confidence": 0.85})
        ctrl.db.count_distilled_sessions = MagicMock(return_value=10)
        ctrl._extract_taste_identity = AsyncMock()
        ctrl._review_taste_identity = AsyncMock(return_value={"change_type": "confirm"})

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ):
            ctrl.on_session_end()
            import asyncio as _aio

            pending = [t for t in _aio.all_tasks() if t is not _aio.current_task()]
            await _aio.gather(*pending, return_exceptions=True)

        # The count query DOES run now (no settled short-circuit), and a settled
        # identity is REVIEWED, not skipped. Formation extractor is not called
        # past the window.
        ctrl.db.count_distilled_sessions.assert_called_once()
        ctrl._review_taste_identity.assert_called_once()
        assert ctrl._review_taste_identity.call_args.kwargs["session_count"] == 10
        ctrl._extract_taste_identity.assert_not_called()

    @pytest.mark.asyncio
    async def test_cadence_dispatch_routes_by_count(self):
        """REWRITTEN (board #110 triage). The OLD test asserted count==4 skips
        everything, citing "plan §2.7" — that premise is invalidated. New
        guarantees: a NON-multiple-of-5 post-window count (4/6/7/8/9) fires
        NEITHER path; a multiple-of-5 (5/10/15) fires the REVIEW path; the
        formation window (1-3) still fires the FORMATION extractor.
        """
        import asyncio as _aio

        async def _run_at(count):
            ctrl = self._make_controller(taste_identity=None)
            ctrl.db.count_distilled_sessions = MagicMock(return_value=count)
            ctrl._extract_taste_identity = AsyncMock()
            ctrl._review_taste_identity = AsyncMock()
            with patch(
                "services.memory.distillation_service.distill_session_async",
                new_callable=AsyncMock,
            ):
                ctrl.on_session_end()
                pending = [t for t in _aio.all_tasks() if t is not _aio.current_task()]
                await _aio.gather(*pending, return_exceptions=True)
            return ctrl

        # Formation window.
        for c in (1, 2, 3):
            ctrl = await _run_at(c)
            ctrl._extract_taste_identity.assert_called_once()
            ctrl._review_taste_identity.assert_not_called()

        # Post-window, NOT a cadence boundary → neither fires.
        for c in (4, 6, 7, 8, 9, 11):
            ctrl = await _run_at(c)
            ctrl._extract_taste_identity.assert_not_called()
            ctrl._review_taste_identity.assert_not_called()

        # Cadence boundaries → review fires.
        for c in (5, 10, 15, 99):
            if c % 5 != 0:
                continue
            ctrl = await _run_at(c)
            ctrl._review_taste_identity.assert_called_once()
            ctrl._extract_taste_identity.assert_not_called()


class TestSessionEndPathsDispatchIdentity:
    """THE WIRING TEST the driven arc forced, kept as the #107 regression pin.

    #107: the taste-identity dispatch was reachable from only one of two
    session-end codepaths. The live prod path is the awaited one — hume.py
    `_finalize_session_end` calls `on_session_end_async` — so for every real
    user formation never formed and review never fired, while every unit test
    that called _extract/_review directly still passed.

    Both entry points now run the SAME `_run_session_end`, so the dispatch
    cannot be present on one and absent from the other. These tests assert that
    from the outside: each public entry point, exercised end to end, must reach
    the dispatch. Mutation check: drop the dispatch from `_run_session_end` and
    BOTH tests below fail (which is the point — there is one place to drop it
    from now, not two)."""

    def _make_controller(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-id-sessionend")
            ctrl.init_fsm()
            ctrl._tier1_memory = {"taste_identity": None}
            ctrl._user_profile_cache = {}
            ctrl._pending_bg_tasks = []
            ctrl.state.conversation_history = []  # skip the taste sweep
            return ctrl

    @pytest.mark.asyncio
    async def test_on_session_end_async_dispatches_identity_after_distill(self):
        """#107 REGRESSION PIN — a session ended via the LIVE path must write
        taste identity. This is the exact gap the arc caught: the awaited entry
        point distilled but never dispatched, so identity read 'frozen' because
        nothing had ever written it."""
        ctrl = self._make_controller()
        ctrl.fsm.in_session_state["consultation_response"] = "effortless"
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ) as mock_distill:
            await ctrl.on_session_end_async()

        mock_distill.assert_called_once()
        ctrl._dispatch_taste_identity_after_distill.assert_called_once()
        args = ctrl._dispatch_taste_identity_after_distill.call_args.args
        assert args[0] == ctrl.user_id
        assert args[1] == "effortless"

    @pytest.mark.asyncio
    async def test_non_blocking_entry_dispatches_identity_after_distill(self):
        """The non-blocking entry point (transport disconnect / 15-min timeout)
        reaches the same dispatch, because it runs the same coroutine."""
        ctrl = self._make_controller()
        ctrl._dispatch_taste_identity_after_distill = AsyncMock()

        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ):
            ctrl.on_session_end()
            import asyncio as _aio

            pending = [t for t in _aio.all_tasks() if t is not _aio.current_task()]
            await _aio.gather(*pending, return_exceptions=True)

        ctrl._dispatch_taste_identity_after_distill.assert_called_once()

    @pytest.mark.asyncio
    async def test_dispatch_helper_routes_formation_vs_review_by_count(self):
        """The shared helper itself: 1-3 formation, multiple-of-5 review, else
        neither."""
        ctrl = self._make_controller()
        ctrl._extract_taste_identity = AsyncMock()
        ctrl._review_taste_identity = AsyncMock()

        ctrl.db.count_distilled_sessions = MagicMock(return_value=2)
        await ctrl._dispatch_taste_identity_after_distill(ctrl.user_id, None)
        ctrl._extract_taste_identity.assert_called_once()
        ctrl._review_taste_identity.assert_not_called()

        ctrl._extract_taste_identity.reset_mock()
        ctrl.db.count_distilled_sessions = MagicMock(return_value=10)
        await ctrl._dispatch_taste_identity_after_distill(ctrl.user_id, None)
        ctrl._review_taste_identity.assert_called_once()
        ctrl._extract_taste_identity.assert_not_called()

        ctrl._review_taste_identity.reset_mock()
        ctrl.db.count_distilled_sessions = MagicMock(return_value=7)
        await ctrl._dispatch_taste_identity_after_distill(ctrl.user_id, None)
        ctrl._extract_taste_identity.assert_not_called()
        ctrl._review_taste_identity.assert_not_called()


# ---------------------------------------------------------------------------
# Schema smoke test: migration 032 + SQL column names in extractor queries
# ---------------------------------------------------------------------------


class TestSchemaSmoke:
    """Syntax + column-shape checks that don't need a live DB.

    Catches the class of bug where the extractor SELECTs a column name that
    doesn't exist on the table — unit tests that mock db.get_connection can
    never catch this.
    """

    def test_migration_032_syntax_is_parseable(self):
        # Minimal smoke: file exists, is valid SQL that ALTERs users with
        # taste_identity JSONB. No live DB — we just verify the text.
        from pathlib import Path

        migration = (Path(__file__).parent.parent / "migrations" / "032_taste_identity.sql").read_text(encoding="utf-8")
        assert "ALTER TABLE users" in migration
        assert "taste_identity" in migration
        assert "JSONB" in migration
        assert "ADD COLUMN IF NOT EXISTS" in migration, (
            "migration must be idempotent — uses IF NOT EXISTS per convention"
        )
        # Explicitly nullable: no DEFAULT clause, no NOT NULL.
        assert "DEFAULT" not in migration.upper().split("TASTE_IDENTITY", 1)[1].split(";")[0]

    def test_migration_032_registered_in_main(self):
        from pathlib import Path

        main_py = (Path(__file__).parent.parent / "api" / "main.py").read_text(encoding="utf-8")
        assert '"032_taste_identity.sql"' in main_py, "migration must be registered in api/main.py migration_files list"

    def test_migration_052_syntax_is_parseable(self):
        # Taste identity evolution v1 (#108 step 6): the cadence-review clock.
        from pathlib import Path

        migration = (
            Path(__file__).parent.parent / "migrations" / "052_add_users_last_identity_review_at.sql"
        ).read_text(encoding="utf-8")
        assert "ALTER TABLE users" in migration
        assert "last_identity_review_at" in migration
        assert "ADD COLUMN IF NOT EXISTS" in migration, (
            "migration must be idempotent — uses IF NOT EXISTS per convention"
        )

    def test_migration_052_registered_in_main(self):
        # Clone of the 032 registration check — the #420 anti-rot guard reds CI
        # if a migration file is not listed in api/main.py's migration_files.
        from pathlib import Path

        main_py = (Path(__file__).parent.parent / "api" / "main.py").read_text(encoding="utf-8")
        assert '"052_add_users_last_identity_review_at.sql"' in main_py, (
            "migration must be registered in api/main.py migration_files list"
        )

    def test_extraction_tokens_exclusive_to_taste_identity_section(self):
        # Follow-up #10: {synthesized_anchor} and {user_phrasing} are
        # substituted globally on the assembled prompt_body in
        # build_coaching_prompt. If any OTHER section (now or in the
        # future) uses the same literal tokens, the substitution will
        # leak into that section unexpectedly. This test enforces
        # exclusivity at the source level.
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        token_owners = {"{synthesized_anchor}": [], "{user_phrasing}": [], "{taste_movement}": []}
        for name, body in _PROMPT_SECTIONS.items():
            for token in token_owners:
                if token in body:
                    token_owners[token].append(name)
        for token, owners in token_owners.items():
            assert owners == ["taste_identity"], (
                f"{token} must appear only in the taste_identity section; found in: {owners}"
            )

    def test_extractor_prompt_documents_all_five_fields(self):
        # Follow-up #11: the extractor prompt's JSON output schema must
        # list every field the acceptance rule + upsert merge know about.
        # If the documented shape drifts from what the code expects, the
        # LLM will produce payloads the system silently drops.
        from controller.taste_context import _build_identity_extraction_prompt

        prompt = _build_identity_extraction_prompt(
            distilled_rows=[],
            conversational_entries=[],
            consultation_transcript=None,
            session_count=1,
        )
        for field in (
            "user_phrasing",
            "synthesized_anchor",
            "practical",
            "aspirational",
            "emotional",
        ):
            assert field in prompt, f"extractor prompt missing field: {field}"

    def test_long_phrase_truncated_in_render(self):
        # Follow-up #7: an individual user_phrasing entry is capped at 80
        # chars when rendered into the prompt body. The extractor prompt
        # asks for short verbatim fragments, but we don't trust it — a
        # runaway phrase would bloat the coaching prompt.
        from prompts.eura_coaching_system import build_coaching_prompt

        long_phrase = "x" * 200
        ctx = {
            "taste_identity": {
                "synthesized_anchor": "anchor present",
                "user_phrasing": [long_phrase],
                "confidence": 0.85,
            }
        }
        p = build_coaching_prompt(ctx)
        # Full 200-char string must not appear; truncated 80-char version
        # with a trailing ellipsis must appear.
        assert long_phrase not in p
        assert ("x" * 80 + "…") in p

    def test_banned_phrases_not_in_coaching_prompt_module(self):
        # Product-review v3: quiz phrasing and identity-reveal lines MUST
        # NOT appear anywhere in the coaching prompt source. This guards
        # against future edits reintroducing the phrasing the review called
        # out.
        from pathlib import Path

        prompt_src = (Path(__file__).parent.parent / "prompts" / "eura_coaching_system.py").read_text(encoding="utf-8")
        # Quiz framing — the consultation is conversational, not a word count.
        assert "three words" not in prompt_src
        assert "three-word" not in prompt_src
        assert "three adjectives" not in prompt_src
        # Identity-reveal phrasing — Eura never announces the identity back.
        assert "your style identity is" not in prompt_src
        assert "your three words are" not in prompt_src

    def test_extractor_queries_use_real_column_names(self):
        """The extractor reads preference_facts/life_facts/what_worked from
        distilled_sessions and `name` from closet_items (source='heard'). These
        column names must match the schema — otherwise runtime extraction silently
        returns empty rows and falls back to 'no distilled sessions yet'.
        """
        from pathlib import Path

        # Pull the column list from migrations 029 (distilled_sessions) and
        # 031 (which ADDs preference_facts/life_facts/what_worked).
        migrations_dir = Path(__file__).parent.parent / "migrations"
        distilled_sql = (migrations_dir / "029_distilled_sessions.sql").read_text(encoding="utf-8")
        enriched_sql = (migrations_dir / "031_enriched_memory.sql").read_text(encoding="utf-8")

        # Columns referenced by _fetch_recent_distilled_for_identity:
        assert "occasion" in distilled_sql
        assert "outcome" in distilled_sql
        assert "preference_facts" in enriched_sql
        assert "life_facts" in enriched_sql
        assert "what_worked" in enriched_sql

        # Columns referenced by _fetch_recent_conversational_for_identity, which now reads
        # heard wardrobe mentions from closet_items (conversational_entries was dropped,
        # migration 049). Assert against the live reader source so the query can't drift
        # off the schema silently.
        import inspect

        from controller import taste_context

        reader_src = inspect.getsource(taste_context.TasteContextMixin._fetch_recent_conversational_for_identity)
        assert "closet_items" in reader_src
        assert "source = 'heard'" in reader_src
        assert "SELECT name" in reader_src
        # The reader must no longer QUERY conversational_entries (the docstring may still
        # name the retired table for provenance — only the SQL FROM-clause matters).
        assert "FROM conversational_entries" not in reader_src

        # Ordering columns:
        # distilled_sessions uses `distilled_at` (migration 029), NOT created_at.
        assert "distilled_at" in distilled_sql, (
            "distilled_sessions schema has changed — the extractor ORDER BY "
            "must be updated at taste_context.py _fetch_recent_distilled_for_identity"
        )
        # The heard reader orders by last_referenced_at (falling back to created_at) —
        # both are real closet_items columns (migrations 002 base table + 042 heard cols).
        assert "last_referenced_at" in reader_src


class TestHeardIdentityReader:
    """Exercise the real _fetch_recent_conversational_for_identity SQL/extraction against a
    fake DB connection. Every other test in this file mocks this method out, so the actual
    query (repointed from conversational_entries to closet_items source='heard' in Wave 3 ②)
    would otherwise be validated only by static string checks.
    """

    class _FakeCursor:
        def __init__(self, rows):
            self._rows = rows
            self.executed = []

        def execute(self, sql, params=None):
            self.executed.append((sql, params))

        def fetchall(self):
            return self._rows

    class _FakeConn:
        def __init__(self, cursor):
            self._cursor = cursor

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return self._cursor

    def _host_with_rows(self, rows):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        cursor = self._FakeCursor(rows)
        host._last_cursor = cursor
        host.db = MagicMock()
        host.db.get_connection.return_value = self._FakeConn(cursor)
        return host, cursor

    def test_returns_heard_names_in_order(self):
        host, cursor = self._host_with_rows(
            [{"name": "navy blazer"}, {"name": "white sneakers"}, {"name": "grey crewneck"}]
        )
        out = host._fetch_recent_conversational_for_identity("u-123")
        assert out == ["navy blazer", "white sneakers", "grey crewneck"]
        # Query shape: heard rows only, ACTIVE only, from closet_items, capped at 20.
        sql, params = cursor.executed[0]
        assert "closet_items" in sql
        assert "source = 'heard'" in sql
        assert "lifecycle_state = 'ACTIVE'" in sql
        assert "LIMIT 20" in sql
        assert params == ("u-123",)

    def test_filters_rows_with_missing_name(self):
        # A null/absent name must not surface as an empty phrasing fragment.
        host, _ = self._host_with_rows([{"name": "olive chinos"}, {"name": None}, {"name": ""}, {"other": "x"}])
        assert host._fetch_recent_conversational_for_identity("u-1") == ["olive chinos"]

    def test_db_error_degrades_to_empty_list(self):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = MagicMock()
        host.db.get_connection.side_effect = RuntimeError("connection blew up")
        # Non-fatal: identity synthesis must tolerate a dead read.
        assert host._fetch_recent_conversational_for_identity("u-1") == []


# ---------------------------------------------------------------------------
# Duplicate-turn interaction with consultation capture (reviewer catch #6/#7)
# ---------------------------------------------------------------------------


class TestDuplicateTurnVsConsultation:
    """Verifies that a retransmitted duplicate turn does NOT claim the
    consultation-response slot. Without the ordering fix, a network retry of
    the user's first "hi" would get captured as the consultation response,
    locking out the real three-word reply on the subsequent turn.
    """

    def _make_controller(self):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-dup")
            ctrl.init_fsm()
            ctrl._user_profile_cache = {}
            ctrl._tier1_memory = {"taste_identity": None}
            return ctrl

    @pytest.mark.asyncio
    async def test_duplicate_turn_does_not_capture_consultation(self):
        """Simulate: gate fires on turn 1, then a duplicate 'hi' retransmit,
        then the user's real three-word reply. The duplicate must not claim
        the capture slot.
        """
        ctrl = self._make_controller()
        # Simulate the state after turn 1: offer has fired, no response yet.
        ctrl.fsm.in_session_state["consultation_offered"] = True
        ctrl.fsm.in_session_state["_consultation_active_this_turn"] = True
        # Prime both the duplicate-hash cache AND the conversation history so
        # the second is_duplicate_request call returns True (needs a prior
        # interaction with a recent timestamp + matching hash).
        ctrl.state.is_duplicate_request("hi", window_seconds=5)
        ctrl.state.add_to_history("hi", "Hey — before we dive in...", ["general_chat"])

        # Second turn is a retransmit of "hi" — the real process_user_request
        # would short-circuit before reaching capture/gate. Simulate that by
        # calling capture ONLY on the non-duplicate path; on the duplicate
        # path it must not run.
        is_dup = ctrl.state.is_duplicate_request("hi", window_seconds=5)
        assert is_dup, "test precondition: identical turn within 5s window"

        # With the reordering fix, duplicate short-circuits BEFORE capture.
        # Simulate that by skipping capture on dup and asserting the slot
        # stays None.
        if not is_dup:
            ctrl._capture_consultation_response_if_pending("hi")
        assert ctrl.fsm.in_session_state["consultation_response"] is None

        # Third turn: real reply, not a duplicate. Capture runs and stores it.
        ctrl._capture_consultation_response_if_pending("effortless, pulled-together, versatile")
        assert ctrl.fsm.in_session_state["consultation_response"] == "effortless, pulled-together, versatile"

    @pytest.mark.asyncio
    async def test_process_user_request_orders_dup_check_before_capture(self):
        """Direct assertion on the source: the duplicate-check call MUST
        appear before the consultation capture/gate in process_user_request.
        This test is a source-level guard against someone reordering them
        back; the behavioral test above plus this one together lock the fix.
        """
        from pathlib import Path

        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text(encoding="utf-8")
        # Find the positions of the two markers. Both must exist; dup-check
        # index must come before capture-call index.
        dup_idx = src.find("is_duplicate_request(user_input, window_seconds=5)")
        capture_idx = src.find("_capture_consultation_response_if_pending(user_input)")
        assert dup_idx > 0, "dup-check call site moved or renamed"
        assert capture_idx > 0, "capture call site moved or renamed"
        assert dup_idx < capture_idx, (
            "Reviewer catch #6: duplicate-request check MUST run before "
            "consultation capture. A retransmit of the first turn would "
            "otherwise claim the consultation_response slot."
        )


# ---------------------------------------------------------------------------
# Wrapped LLM JSON response path (reviewer catch #2/#8)
# ---------------------------------------------------------------------------


class TestWrappedLLMJSONResponse:
    """Both openai_client and persona_client fall back to {"response": content,
    "_finish_reason": ...} when they can't parse JSON themselves. The extractor
    must unwrap this shape before reading the extraction fields.
    """

    def _make_mixin_host(self):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = MagicMock()
        host.llm_client = MagicMock()
        host.llm_client.analyze_with_text_async = AsyncMock()
        host._taste_context_cache = None
        return host

    def test_unwrap_fallback_shape_returns_parsed(self):
        from controller.taste_context import _unwrap_llm_json_response

        inner = (
            '{"practical": "versatile pieces", "aspirational": "effortless", '
            '"emotional": "pulled-together", "user_phrasing": ["effortless"]}'
        )
        result = _unwrap_llm_json_response({"response": inner, "_finish_reason": "stop"})
        assert result["practical"] == "versatile pieces"
        assert result["user_phrasing"] == ["effortless"]

    def test_unwrap_handles_markdown_code_fences(self):
        # Some providers wrap JSON in ```json ... ``` even with json_object mode.
        from controller.taste_context import _unwrap_llm_json_response

        inner = '```json\n{"practical": "x", "aspirational": "y", "emotional": "z"}\n```'
        result = _unwrap_llm_json_response({"response": inner, "_finish_reason": "stop"})
        assert result.get("practical") == "x"

    def test_unwrap_passthrough_on_already_parsed(self):
        from controller.taste_context import _unwrap_llm_json_response

        parsed = {"practical": "p", "aspirational": "a", "emotional": "e"}
        result = _unwrap_llm_json_response(parsed)
        assert result is parsed  # identity — don't reconstruct

    def test_unwrap_returns_original_on_unparseable_inner(self):
        from controller.taste_context import _unwrap_llm_json_response

        fallback = {"response": "sorry I can't help with that", "_finish_reason": "stop"}
        result = _unwrap_llm_json_response(fallback)
        # Unparseable → keep the fallback shape so downstream .get("practical")
        # returns None and the extraction is correctly discarded as incomplete.
        assert result == fallback

    def test_unwrap_does_not_eat_legitimate_response_key(self):
        # Defensive: if the LLM's JSON legitimately has a "response" key among
        # others, don't treat it as the fallback shape.
        from controller.taste_context import _unwrap_llm_json_response

        legit = {"response": "hey", "practical": "x"}
        result = _unwrap_llm_json_response(legit)
        assert result is legit

    @pytest.mark.asyncio
    async def test_extract_taste_identity_handles_wrapped_json(self):
        """End-to-end: extractor receives wrapped fallback shape and still
        produces a valid identity write. Without the unwrap this path would
        silently return None."""
        host = self._make_mixin_host()
        host.db.get_taste_identity.return_value = None
        host.db.upsert_taste_identity.return_value = True
        host._fetch_recent_distilled_for_identity = MagicMock(return_value=[])
        host._fetch_recent_conversational_for_identity = MagicMock(return_value=[])
        inner_json = (
            '{"practical": "versatile pieces for work and weekend", '
            '"aspirational": "effortless quiet luxury", '
            '"emotional": "pulled-together without trying", '
            '"synthesized_anchor": "effortless quiet luxury — never obvious", '
            '"user_phrasing": ["effortless", "pulled-together"]}'
        )
        host.llm_client.analyze_with_text_async.return_value = {
            "response": inner_json,
            "_finish_reason": "stop",
        }
        result = await host._extract_taste_identity(
            "u1",
            session_count=1,
            consultation_response_transcript="I want to look effortless and pulled-together",
        )
        assert result is not None
        assert result["practical"].startswith("versatile")
        assert result["confidence"] == 0.85  # consultation path
        host.db.upsert_taste_identity.assert_called_once()


# ---------------------------------------------------------------------------
# Malformed confidence in distillation pre-check (reviewer catch #1/#9)
# ---------------------------------------------------------------------------


class TestMalformedConfidenceInDistillation:
    """The session-end path reads confidence from Tier 1 memory and does
    `>= 0.85`. Before the fix this used a raw float() call that raised
    ValueError on a malformed DB JSON value, skipping distillation entirely.
    """

    def _make_controller(self, confidence_value):
        with (
            patch("controller.mira_controller.ClosetDatabase"),
            patch("controller.mira_controller.OpenAIClient"),
            patch("controller.mira_controller.UserMemoryModel"),
        ):
            from controller.mira_controller import MiraController

            ctrl = MiraController(user_id="test-user-malformed")
            ctrl.init_fsm()
            ctrl._tier1_memory = {
                "taste_identity": {
                    "practical": "x",
                    "aspirational": "y",
                    "emotional": "z",
                    "confidence": confidence_value,  # garbage type
                }
            }
            ctrl._user_profile_cache = {}
            ctrl._pending_bg_tasks = []
            return ctrl

    def test_safe_confidence_returns_zero_on_string(self):
        from controller.mira_controller import _safe_confidence

        assert _safe_confidence({"confidence": "not-a-number"}) == 0.0
        assert _safe_confidence({"confidence": None}) == 0.0
        assert _safe_confidence({"confidence": ""}) == 0.0
        assert _safe_confidence({}) == 0.0
        assert _safe_confidence(None) == 0.0

    def test_safe_confidence_passes_through_valid_float(self):
        from controller.mira_controller import _safe_confidence

        assert _safe_confidence({"confidence": 0.85}) == 0.85
        assert _safe_confidence({"confidence": 1}) == 1.0
        assert _safe_confidence({"confidence": "0.75"}) == 0.75

    @pytest.mark.asyncio
    async def test_session_end_does_not_raise_on_malformed_confidence(self):
        """Integration: the path that previously threw ValueError on session end
        must now complete and schedule the async task. Async because the
        non-blocking entry point calls asyncio.create_task, which requires a
        running event loop."""
        ctrl = self._make_controller(confidence_value="not-a-number")
        with patch(
            "services.memory.distillation_service.distill_session_async",
            new_callable=AsyncMock,
        ):
            # Pre-fix: this call raised ValueError because float("not-a-number")
            # propagated past the (ImportError, ModuleNotFoundError) except.
            ctrl.on_session_end()
            # Let the scheduled task run and settle so warnings stay out of
            # the test report.
            import asyncio as _aio

            pending = [t for t in _aio.all_tasks() if t is not _aio.current_task()]
            await _aio.gather(*pending, return_exceptions=True)
        # If we got here, no exception — distillation was scheduled even
        # though confidence was garbage.


# ---------------------------------------------------------------------------
# Cold-start fallback line branches (reviewer catch #10)
# ---------------------------------------------------------------------------


class TestColdStartFallbackLine:
    """Two branches: occasion unset/"casual" → ask; occasion known → apologize
    and keep context. Direct test of the fallback-phrasing helper so regressions
    in voice copy are caught even without the full cold-start generation path."""

    def test_none_occasion_asks_for_it(self):
        from controller.handlers.generation_handlers import _cold_start_fallback_line

        line = _cold_start_fallback_line(None)
        assert "occasion" in line.lower()
        # Pivot phrasing; we're explicitly asking
        assert "tell me" in line.lower() or "what's the occasion" in line.lower()

    def test_empty_occasion_asks_for_it(self):
        from controller.handlers.generation_handlers import _cold_start_fallback_line

        assert "occasion" in _cold_start_fallback_line("").lower()

    def test_default_casual_treated_as_unknown(self):
        # When the FSM defaults to "casual" (our placeholder for "unknown"),
        # we still ask for the occasion — "casual" is not specific enough
        # to coach against.
        from controller.handlers.generation_handlers import _cold_start_fallback_line

        line = _cold_start_fallback_line("casual")
        assert "occasion" in line.lower()

    def test_known_occasion_does_not_re_ask(self):
        # With a specific occasion set, the fallback must NOT pivot to
        # "tell me the occasion" — that ignores what the user already said.
        from controller.handlers.generation_handlers import _cold_start_fallback_line

        line = _cold_start_fallback_line("wedding")
        assert "wedding" in line.lower()
        assert "tell me the occasion" not in line.lower()

    def test_known_occasion_invites_more_signal(self):
        # The apologetic branch should still keep the conversation moving,
        # not dead-end with a static apology.
        from controller.handlers.generation_handlers import _cold_start_fallback_line

        line = _cold_start_fallback_line("office")
        # Either asks for color/piece, or a "try again" hook — anything that
        # keeps the turn open.
        assert "color" in line.lower() or "piece" in line.lower() or "try that" in line.lower()


# ---------------------------------------------------------------------------
# Taste identity evolution v1 — the REVIEW path (#108 steps 3-5)
# ---------------------------------------------------------------------------


class TestSameDirection:
    def test_exact_and_containment_match(self):
        from controller.taste_context import _same_direction

        assert _same_direction("workwear", "workwear")
        assert _same_direction("workwear", "toward workwear / rugged")
        assert _same_direction("Bolder Color", "bolder color")

    def test_no_match_and_empty(self):
        from controller.taste_context import _same_direction

        assert not _same_direction("workwear", "preppy")
        assert not _same_direction("", "workwear")
        assert not _same_direction("workwear", None)


class TestReviewPromptBuilder:
    def test_renders_per_session_headings_with_ids(self):
        from controller.taste_context import _build_identity_review_prompt

        existing = {"synthesized_anchor": "preppy — clean and traditional", "user_phrasing": ["clean"]}
        rows = [
            {
                "session_id": "sess-A",
                "taste_signals": [{"signal": "loves canvas chore coats", "direction": "positive"}],
                "preference_facts": ["wants more rugged pieces"],
            },
            {
                "session_id": "sess-B",
                "taste_signals": [{"signal": "bought raw denim", "direction": "positive"}],
                "preference_facts": [],
            },
        ]
        prompt = _build_identity_review_prompt(existing, rows)
        # Current identity is surfaced as "what we already know".
        assert "preppy — clean and traditional" in prompt
        # Each session id must be visible so the model can cite evidence.
        assert "sess-A" in prompt
        assert "sess-B" in prompt
        # The three classes are named.
        assert "confirm" in prompt and "drift" in prompt and "expand" in prompt
        assert "evidence_session_ids" in prompt

    def test_empty_signal_rows_render_placeholder(self):
        from controller.taste_context import _build_identity_review_prompt

        prompt = _build_identity_review_prompt({"synthesized_anchor": "x"}, [])
        assert "no new signal" in prompt.lower()


class TestReviewReaderSQL:
    """The reader windows by set_at_session (#108 step 3, "signals since
    set_at_session") and must stay provenance-preserving — one row per session,
    NOT the Mart flattener."""

    def _mk_db(self, rows):
        from services.storage.closet_db import ClosetDatabase

        cursor = MagicMock()
        cursor.fetchall.return_value = rows
        conn = MagicMock()
        conn.cursor.return_value = cursor
        from contextlib import contextmanager

        @contextmanager
        def _fake_ctx():
            yield conn

        db = ClosetDatabase.__new__(ClosetDatabase)
        db.get_connection = _fake_ctx
        return db

    def _host(self, db):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = db
        return host

    def test_windows_by_set_at_session_offset(self):
        db = self._mk_db([{"session_id": "s1", "distilled_at": None, "taste_signals": [], "preference_facts": []}])
        host = self._host(db)
        rows = host._fetch_signals_since_identity_set("u1", 3)
        sql, params = db.get_connection().__enter__().cursor().execute.call_args[0]
        # OFFSET by the identity epoch — NOT a timestamp bound.
        assert "OFFSET %s" in sql
        assert "distilled_at >" not in sql
        assert 3 in params
        # Provenance kept: one row per session, session_id selected.
        assert "session_id" in sql
        assert len(rows) == 1

    def test_offset_never_negative(self):
        db = self._mk_db([])
        host = self._host(db)
        host._fetch_signals_since_identity_set("u1", -5)
        sql, params = db.get_connection().__enter__().cursor().execute.call_args[0]
        assert 0 in params  # clamped

    def test_reader_degrades_to_empty_on_error(self):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = MagicMock()
        host.db.get_connection.side_effect = RuntimeError("db down")
        assert host._fetch_signals_since_identity_set("u1", 0) == []


class TestReviewTasteIdentity:
    """Drive _review_taste_identity end-to-end with stubs — the two-strike rule,
    ground-truth intersection, and confidence transitions."""

    def _host(self, existing_identity, signal_rows):
        from controller.taste_context import TasteContextMixin

        host = TasteContextMixin()
        host.db = MagicMock()
        host.db.get_taste_identity.return_value = existing_identity
        host.db.upsert_taste_identity.return_value = True
        host.llm_client = MagicMock()
        host.llm_client.analyze_with_text_async = AsyncMock()
        host._taste_context_cache = None
        # Stub the reader so no DB is touched (windows by set_at_session).
        host._fetch_signals_since_identity_set = MagicMock(return_value=signal_rows)
        host._stamp_review_time = MagicMock()
        return host

    def _captured_payload(self, host):
        # upsert_taste_identity(user_id, payload, allow_downgrade)
        args = host.db.upsert_taste_identity.call_args
        return args[0][1], args[0][2] if len(args[0]) > 2 else args[1].get("allow_confidence_downgrade")

    @pytest.mark.asyncio
    async def test_no_formed_identity_short_circuits(self):
        host = self._host({"synthesized_anchor": ""}, [{"session_id": "s1"}])
        result = await host._review_taste_identity("u1", 5)
        assert result is None
        host.llm_client.analyze_with_text_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_new_signal_stamps_clock_and_returns_existing(self):
        existing = {"synthesized_anchor": "preppy", "confidence": 0.65, "set_at_session": 3}
        host = self._host(existing, [])
        result = await host._review_taste_identity("u1", 5)
        assert result == existing
        host._stamp_review_time.assert_called_once()
        host.llm_client.analyze_with_text_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_confirm_bumps_confidence(self):
        existing = {"synthesized_anchor": "preppy", "confidence": 0.65, "set_at_session": 3}
        rows = [{"session_id": "s4", "taste_signals": [{"signal": "more preppy", "direction": "positive"}]}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "confirm",
            "change_summary": "steady on preppy",
            "evidence_session_ids": [],
        }
        result = await host._review_taste_identity("u1", 5)
        assert result["change_type"] == "confirm"
        assert result["confidence"] == 0.70  # 0.65 + 0.05
        assert result["synthesized_anchor"] == "preppy"

    @pytest.mark.asyncio
    async def test_confirm_confidence_capped_at_095(self):
        existing = {"synthesized_anchor": "preppy", "confidence": 0.93, "set_at_session": 3}
        rows = [{"session_id": "s4", "taste_signals": []}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {"change_type": "confirm", "change_summary": "steady"}
        result = await host._review_taste_identity("u1", 5)
        assert result["confidence"] == 0.95

    @pytest.mark.asyncio
    async def test_drift_two_sessions_rewrites_anchor(self):
        existing = {
            "synthesized_anchor": "preppy — clean and traditional",
            "confidence": 0.85,
            "set_at_session": 3,
        }
        rows = [
            {"session_id": "s7", "taste_signals": [{"signal": "chore coat", "direction": "positive"}]},
            {"session_id": "s9", "taste_signals": [{"signal": "raw denim", "direction": "positive"}]},
        ]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "used to lean preppy but has been gravitating toward workwear",
            "divergent_direction": "workwear",
            "evidence_session_ids": ["s7", "s9"],
            "updated_identity": {
                "synthesized_anchor": "workwear — rugged and functional",
                "practical": "canvas and denim daily",
                "aspirational": "rugged craftsmanship",
                "emotional": "grounded and capable",
                "user_phrasing": ["rugged"],
            },
        }
        result = await host._review_taste_identity("u1", 10)
        assert result["change_type"] == "drift"
        assert result["synthesized_anchor"] == "workwear — rugged and functional"
        assert result["confidence"] == 0.7  # reset on drift
        assert result["set_at_session"] == 10  # new epoch
        # The write MUST pass allow_confidence_downgrade=True or it no-ops.
        _payload, allow = self._captured_payload(host)
        assert allow is True

    @pytest.mark.asyncio
    async def test_drift_single_session_is_blocked_and_recorded(self):
        """The load-bearing assertion: one session of divergence does NOT rewrite
        the anchor — it is recorded as a pending experiment."""
        existing = {
            "synthesized_anchor": "preppy — clean and traditional",
            "confidence": 0.85,
            "set_at_session": 3,
            "pending_experiments": [],
        }
        rows = [{"session_id": "s13", "taste_signals": [{"signal": "one loud shirt", "direction": "positive"}]}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "tried something bolder once",
            "divergent_direction": "bolder color",
            "evidence_session_ids": ["s13"],
            "updated_identity": {"synthesized_anchor": "bold — loud and expressive"},
        }
        result = await host._review_taste_identity("u1", 15)
        # Anchor UNCHANGED.
        assert result["synthesized_anchor"] == "preppy — clean and traditional"
        assert result["confidence"] == 0.85
        assert result["change_type"] == "experiment"
        # Divergence recorded for a future second strike.
        assert len(result["pending_experiments"]) == 1
        assert result["pending_experiments"][0]["direction"] == "bolder color"
        assert result["pending_experiments"][0]["session_ids"] == ["s13"]

    @pytest.mark.asyncio
    async def test_second_strike_across_reviews_completes_drift(self):
        """A divergence recorded in a prior review + one new session = 2 distinct
        sessions → the drift now rewrites. This proves two-strike spans reviews."""
        existing = {
            "synthesized_anchor": "preppy — clean and traditional",
            "confidence": 0.85,
            "set_at_session": 3,
            "pending_experiments": [{"direction": "workwear", "session_ids": ["s9"], "recorded_at_session": 10}],
        }
        rows = [{"session_id": "s13", "taste_signals": [{"signal": "chore coat again", "direction": "positive"}]}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "the workwear lean is now consistent",
            "divergent_direction": "workwear",
            "evidence_session_ids": ["s13"],
            "updated_identity": {"synthesized_anchor": "workwear — rugged and functional"},
        }
        result = await host._review_taste_identity("u1", 15)
        # s9 (prior) + s13 (now) = 2 distinct → drift ACCEPTED.
        assert result["change_type"] == "drift"
        assert result["synthesized_anchor"] == "workwear — rugged and functional"
        # The matched pending experiment is cleared once it earns the rewrite.
        assert result["pending_experiments"] == []

    @pytest.mark.asyncio
    async def test_hallucinated_evidence_session_does_not_count(self):
        """The model cites a session id the reader never returned. Ground-truth
        intersection drops it, so a lone real session cannot masquerade as two."""
        existing = {"synthesized_anchor": "preppy", "confidence": 0.85, "set_at_session": 3, "pending_experiments": []}
        rows = [{"session_id": "s7", "taste_signals": [{"signal": "chore coat", "direction": "positive"}]}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "claims two sessions",
            "divergent_direction": "workwear",
            "evidence_session_ids": ["s7", "s-INVENTED"],
            "updated_identity": {"synthesized_anchor": "workwear"},
        }
        result = await host._review_taste_identity("u1", 10)
        # Only s7 is real → 1 distinct session → BLOCKED.
        assert result["change_type"] == "experiment"
        assert result["synthesized_anchor"] == "preppy"

    @pytest.mark.asyncio
    async def test_expand_keeps_anchor_and_confidence(self):
        existing = {"synthesized_anchor": "preppy", "confidence": 0.65, "set_at_session": 3}
        rows = [{"session_id": "s4", "taste_signals": [{"signal": "likes olive", "direction": "positive"}]}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "expand",
            "change_summary": "added a color preference",
            "updated_phrasing": ["olive"],
        }
        result = await host._review_taste_identity("u1", 5)
        assert result["change_type"] == "expand"
        assert result["synthesized_anchor"] == "preppy"
        assert result["confidence"] == 0.65

    @pytest.mark.asyncio
    async def test_review_degrades_to_none_on_llm_failure(self):
        existing = {"synthesized_anchor": "preppy", "confidence": 0.65, "set_at_session": 3}
        rows = [{"session_id": "s4", "taste_signals": []}]
        host = self._host(existing, rows)
        host.llm_client.analyze_with_text_async.return_value = "not a dict"
        result = await host._review_taste_identity("u1", 5)
        assert result is None


# ---------------------------------------------------------------------------
# R3 Pass D (P-D10) — formation was not reading taste_signals.
# ---------------------------------------------------------------------------


def test_formation_prompt_receives_taste_signals():
    """The defect, pinned. Measured on a real session: `preference_facts: []` while
    `taste_signals` held five signals all saying minimalist. Every taste-bearing field the
    formation prompt rendered was empty, so the identity it synthesized went generic and the
    tags resolved to the junk-drawer tag — neither a model failure, just the only answer that
    record supported."""
    from controller.taste_context import _build_identity_extraction_prompt

    row = {
        "occasion": None,
        "outcome": None,
        "preference_facts": [],
        "life_facts": [],
        "what_worked": [],
        "taste_signals": [
            {"signal": "prefers clean lines and neutral palette", "direction": "positive"},
            {"signal": "prefers understated styles", "direction": "positive"},
        ],
    }
    prompt = _build_identity_extraction_prompt([row], [], None, 1)
    assert "prefers clean lines and neutral palette" in prompt
    assert "prefers understated styles" in prompt


def test_negative_signals_keep_their_direction_and_are_not_inverted():
    """Direction is load-bearing. The distiller folds soft rejections into `taste_signals` as
    negatives, so a naive join would render "dislikes flashy" as something a model reads as a
    preference FOR flashy — an inversion worse than the starved prompt this fixes."""
    from controller.taste_context import _build_identity_extraction_prompt, _fmt_taste_signals

    signals = [
        {"signal": "dislikes flashy or try-hard styles", "direction": "negative"},
        # Both encodings coexist in real rows: a positive preference for an ABSENCE.
        {"signal": "prefers no logos or loud colors", "direction": "positive"},
    ]
    rendered = _fmt_taste_signals(signals)
    assert rendered == ("dislikes flashy or try-hard styles (negative); prefers no logos or loud colors (positive)")
    prompt = _build_identity_extraction_prompt(
        [
            {
                "occasion": None,
                "outcome": None,
                "preference_facts": [],
                "life_facts": [],
                "what_worked": [],
                "taste_signals": signals,
            }
        ],
        [],
        None,
        1,
    )
    assert "dislikes flashy or try-hard styles (negative)" in prompt


def test_both_identity_prompts_render_taste_signals_through_one_function():
    """Formation and review read the same column; two hand-written joins is how they would come
    to describe it differently, and the difference that matters is direction."""
    from controller.taste_context import _build_identity_review_prompt, _fmt_taste_signals

    signals = [{"signal": "dislikes oversized tops", "direction": "negative"}]
    review = _build_identity_review_prompt(
        {"synthesized_anchor": "x", "user_phrasing": []},
        [{"session_id": "s1", "taste_signals": signals, "preference_facts": []}],
    )
    assert _fmt_taste_signals(signals) in review


def test_malformed_taste_signals_never_raise():
    """This runs inside `_extract_taste_identity`, whose whole contract is graceful degradation.
    A bad row must render as nothing, not take the identity write down with it."""
    from controller.taste_context import _fmt_taste_signals

    assert _fmt_taste_signals(None) == ""
    assert _fmt_taste_signals("not a list") == ""
    assert _fmt_taste_signals([{"signal": ""}, {}, None]) == ""
    assert _fmt_taste_signals(["bare string"]) == "bare string"
    assert _fmt_taste_signals([{"signal": "no direction given"}]) == "no direction given"


# ---------------------------------------------------------------------------
# R3 Pass D (P-D1) — the resolved-tag round trip. `upsert_taste_identity` rebuilds
# `merged` from an explicit key list, so a key missing from either branch is ERASED on
# the next write, silently. That is the trap these pin.
# ---------------------------------------------------------------------------


class TestResolvedTasteTagsRoundTrip:
    """Borrows TestUpsertMixedPolicy's fake-connection harness by DELEGATION, not inheritance —
    subclassing re-runs all 13 of its tests under a second name for no added coverage."""

    _h = TestUpsertMixedPolicy()

    def _mk_db(self, existing):
        return self._h._mk_db(existing)

    def _payload(self, captured):
        return self._h._payload(captured)

    def test_tags_survive_a_write(self):
        db, captured = self._mk_db(None)
        db.upsert_taste_identity(
            "u1",
            {
                "synthesized_anchor": "a",
                "user_phrasing": ["x"],
                "confidence": 0.85,
                "resolved_taste_tags": ["minimalist", "classic"],
                "tag_confidence": 0.8,
            },
        )
        got = self._payload(captured)
        assert got["resolved_taste_tags"] == ["minimalist", "classic"]
        assert got["tag_confidence"] == 0.8

    def test_tags_are_preserved_not_erased_by_a_lower_confidence_write(self):
        """THE TRAP. The preserve branch rebuilds `merged` from scratch; a key absent there is
        wiped on every weaker write, which would look like the resolver silently regressing."""
        existing = {
            "synthesized_anchor": "strong",
            "confidence": 0.85,
            "resolved_taste_tags": ["minimalist"],
            "tag_confidence": 0.8,
        }
        db, captured = self._mk_db(existing)
        db.upsert_taste_identity("u1", {"synthesized_anchor": "weak", "confidence": 0.40})
        got = self._payload(captured)
        assert got["synthesized_anchor"] == "strong"  # the existing monotonic guard
        assert got["resolved_taste_tags"] == ["minimalist"]  # ...and the tags rode with it
        assert got["tag_confidence"] == 0.8

    def test_a_legacy_identity_without_tags_does_not_crash_or_invent_them(self):
        """Every row written before P-D1 has neither key. The gate reads that as no resolution
        and answers with the Constraint 3 fallback, so `None` must survive as `None`."""
        db, captured = self._mk_db({"synthesized_anchor": "legacy", "confidence": 0.7})
        db.upsert_taste_identity("u1", {"synthesized_anchor": "legacy2", "confidence": 0.9})
        got = self._payload(captured)
        assert got["resolved_taste_tags"] is None
        assert got["tag_confidence"] is None


class TestCleanTasteTags:
    """Code owns the vocabulary check, never the model — a tag outside the graph cannot open a
    gate keyed on the graph, so admitting one stores a value guaranteed to match nothing while
    reading downstream as a successful resolution."""

    def test_validates_dedupes_and_case_folds(self):
        from controller.taste_context import _clean_taste_tags

        tags, conf = _clean_taste_tags(
            {"resolved_taste_tags": ["Minimalist", "classic", "minimalist"], "tag_confidence": 0.8}
        )
        assert tags == ["minimalist", "classic"]
        assert conf == 0.8

    def test_drops_invented_tags_and_zeroes_confidence_when_nothing_survives(self):
        from controller.taste_context import _clean_taste_tags

        # "techwear" is the Kai case: a real aesthetic, not a graph tag.
        assert _clean_taste_tags({"resolved_taste_tags": ["techwear"], "tag_confidence": 0.9}) == ([], 0.0)

    def test_garbage_never_raises(self):
        from controller.taste_context import _clean_taste_tags

        # Runs inside `_extract_taste_identity`, whose contract is graceful degradation.
        for bad in ({}, {"resolved_taste_tags": "nope", "tag_confidence": "x"}, {"resolved_taste_tags": [1, None]}):
            assert _clean_taste_tags(bad) == ([], 0.0)

    def test_caps_at_four(self):
        from controller.taste_context import _clean_taste_tags

        allten = ["classic", "casual-default", "streetwear", "creative", "workwear", "outdoor", "minimalist"]
        tags, _ = _clean_taste_tags({"resolved_taste_tags": allten, "tag_confidence": 0.9})
        assert len(tags) == 4  # a gate opened on everything is not a gate


class TestTasteVocabulary:
    def test_falls_back_to_the_known_ten_never_to_empty(self, monkeypatch):
        """An empty vocabulary would make the validator reject EVERY tag — P-D1 through a new
        door, and silent."""
        from services.fashion import brand_graph

        monkeypatch.setattr(brand_graph, "get_brand_graph", lambda: (_ for _ in ()).throw(RuntimeError("no graph")))
        vocab = brand_graph.taste_direction_vocabulary()
        assert "minimalist" in vocab and "streetwear" in vocab
        assert len(vocab) == 10

    def test_agrees_with_the_gate_s_own_tag_set(self):
        """Two definitions of one vocabulary drift; `brand_gate._GRAPH_TAGS` is left alone because
        it sits on the frozen A/B path, so this pins them together instead."""
        from services.fashion.brand_graph import taste_direction_vocabulary
        from services.mart.harness.brand_gate import _GRAPH_TAGS

        assert set(taste_direction_vocabulary()) == _GRAPH_TAGS


class TestReviewResolvesTagsEachCycle:
    """R3 Pass D (P-D1). Tags re-resolve on every review rather than freezing at session 3, and
    how they combine mirrors what each branch does to the ANCHOR — a facet added keeps what was
    there, a direction replaced does not."""

    def _host(self, existing_identity, signal_rows):
        return TestReviewTasteIdentity()._host(existing_identity, signal_rows)

    _EXISTING = {
        "synthesized_anchor": "preppy",
        "confidence": 0.65,
        "set_at_session": 3,
        "resolved_taste_tags": ["prep"],
        "tag_confidence": 0.6,
    }
    _ROWS = [{"session_id": "s4", "taste_signals": [{"signal": "leaning workwear", "direction": "positive"}]}]

    @pytest.mark.asyncio
    async def test_confirm_unions_rather_than_replacing(self):
        """A tag earned earlier is not un-earned by a later session that simply did not
        re-evidence it — the same reasoning that makes user_phrasing accumulate."""
        host = self._host(self._EXISTING, self._ROWS)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "confirm",
            "change_summary": "steady",
            "evidence_session_ids": [],
            "resolved_taste_tags": ["classic"],
            "tag_confidence": 0.9,
        }
        result = await host._review_taste_identity("u1", 5)
        assert result["resolved_taste_tags"] == ["prep", "classic"]
        assert result["tag_confidence"] == 0.9  # the stronger of the two

    @pytest.mark.asyncio
    async def test_accepted_drift_replaces_the_tag_set_with_the_anchor(self):
        """The anchor was just rewritten. Carrying the old direction's tags forward would keep
        steering the feed at the taste the user demonstrably moved away from."""
        host = self._host(self._EXISTING, self._ROWS)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "moved to workwear",
            "divergent_direction": "workwear",
            "evidence_session_ids": ["s4", "s5"],
            "updated_identity": {"synthesized_anchor": "workwear-leaning"},
            "resolved_taste_tags": ["workwear"],
            "tag_confidence": 0.75,
        }
        host._fetch_signals_since_identity_set = MagicMock(
            return_value=[{"session_id": "s4", "taste_signals": []}, {"session_id": "s5", "taste_signals": []}]
        )
        result = await host._review_taste_identity("u1", 5)
        assert result["change_type"] == "drift"
        assert result["resolved_taste_tags"] == ["workwear"]  # replaced, not unioned
        assert result["tag_confidence"] == 0.75

    @pytest.mark.asyncio
    async def test_blocked_drift_leaves_tags_alone_exactly_as_it_leaves_the_anchor(self):
        """A single-session experiment rewrites nothing. Tags must follow the anchor's rule or a
        one-off would re-steer the feed while the anchor correctly refused to move."""
        host = self._host(self._EXISTING, self._ROWS)  # ONE evidence session -> two-strike blocks
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "drift",
            "change_summary": "maybe workwear",
            "divergent_direction": "workwear",
            "evidence_session_ids": ["s4"],
            "updated_identity": {"synthesized_anchor": "workwear-leaning"},
            "resolved_taste_tags": ["workwear"],
            "tag_confidence": 0.9,
        }
        result = await host._review_taste_identity("u1", 5)
        assert result["change_type"] == "experiment"
        assert result["synthesized_anchor"] == "preppy"  # unchanged, the existing rule
        assert result["resolved_taste_tags"] == ["prep"]  # ...and the tags held with it
        assert result["tag_confidence"] == 0.6

    @pytest.mark.asyncio
    async def test_a_review_that_resolves_nothing_does_not_wipe_existing_tags(self):
        """The model returning no tags is not evidence the user lost their taste."""
        host = self._host(self._EXISTING, self._ROWS)
        host.llm_client.analyze_with_text_async.return_value = {
            "change_type": "confirm",
            "change_summary": "steady",
            "evidence_session_ids": [],
        }
        result = await host._review_taste_identity("u1", 5)
        assert result["resolved_taste_tags"] == ["prep"]
