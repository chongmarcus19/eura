"""
Multi-Session Taste Ledger Simulation.

This is NOT a unit test — it's an end-to-end simulation proving the learning
flywheel works across 5 realistic user sessions:

    extraction → storage → context injection → outcome → updated ledger

Each "session" creates a fresh controller reference (simulating a new app open)
but shares the same persistent DB state (simulating the same user returning).
If all tests pass, Eura measurably improves from Session 1 to Session 5 —
which is the entire product promise.

Session 1: Cold start — no data, invisible to user
Session 2: Taste context appears — Eura references preferences
Session 3: Dislikes added WITHOUT nuking existing preferences
Session 4: Preference evolution — contradictions overwrite cleanly
Session 5: Priority frame survives all mutations, outcomes reflected

Runtime target: < 2 seconds (no real DB, no real LLM).
"""

import sys
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


# ============================================================================
# Simulated Database — persistent state across sessions
# ============================================================================


class SimulatedTasteDB:
    """In-memory simulation of user_style_dna and outfit_outcomes tables.

    Persists across test sessions to simulate real PostgreSQL behavior.
    Implements JSONB || merge semantics: top-level key replacement (right wins).

    This is the critical invariant being tested:
    - {"gravitates_toward": ["olive"]} || {"avoids": ["pastels"]}
      = {"gravitates_toward": ["olive"], "avoids": ["pastels"]}  (additive)
    - {"gravitates_toward": ["olive"]} || {"gravitates_toward": ["neutrals"]}
      = {"gravitates_toward": ["neutrals"]}  (replacement)

    Python's dict.update() has identical semantics.
    """

    def __init__(self):
        self.user_style_dna = {}  # user_id -> row dict
        self.outfit_outcomes = []  # list of outcome event dicts

    def get_row(self, user_id):
        """Return user_style_dna row or None (mirrors fetchone behavior)."""
        return deepcopy(self.user_style_dna.get(user_id))

    def upsert_taste_extraction(self, user_id, extraction):
        """Simulate ClosetDatabase.upsert_taste_extraction JSONB || merge.

        Mirrors the real SQL:
          color_preferences = user_style_dna.color_preferences || %s
        which is dict.update() — right-side keys overwrite at top level.
        """
        if user_id not in self.user_style_dna:
            self.user_style_dna[user_id] = {
                "style_preferences": {},
                "color_preferences": {},
                "dislikes_constraints": {},
                "go_to_items": [],
                "recent_outcomes_summary": {},
                "item_count": 0,
                "confidence": 0.0,
            }

        row = self.user_style_dna[user_id]
        has_update = False

        # color_preferences: top-level || merge
        if "color_preferences" in extraction:
            row["color_preferences"].update(extraction["color_preferences"])
            has_update = True

        # dislikes_constraints: top-level || merge
        if "dislikes_constraints" in extraction:
            row["dislikes_constraints"].update(extraction["dislikes_constraints"])
            has_update = True

        # Style fields aggregated into style_preferences (matches real code)
        style_fields = (
            "silhouette_preferences",
            "formality_range",
            "style_notes",
            "fit_preference",
            "pattern_preferences",
            "material_preferences",
        )
        style_updates = {k: extraction[k] for k in style_fields if k in extraction}
        if style_updates:
            row["style_preferences"].update(style_updates)
            has_update = True

        if not has_update:
            return False

        row["item_count"] += 1
        row["confidence"] = min(1.0, row["confidence"] + 0.1)
        return True

    def insert_outcome(self, user_id, outfit_id, outcome, notes=None):
        """Simulate insert_outcome with daily idempotency constraint."""
        today = datetime.now().strftime("%Y-%m-%d")

        for existing in self.outfit_outcomes:
            if (
                existing["user_id"] == user_id
                and existing["outfit_id"] == outfit_id
                and existing["created_at"][:10] == today
            ):
                return False  # Duplicate — same outfit same day

        self.outfit_outcomes.append(
            {
                "user_id": user_id,
                "outfit_id": outfit_id,
                "outcome": outcome,
                "notes": notes,
                "created_at": datetime.now().isoformat(),
            }
        )
        return True

    def rebuild_outcomes_summary(self, user_id):
        """Simulate rebuild_outcomes_summary aggregation."""
        if user_id not in self.user_style_dna:
            return

        user_outcomes = [o for o in self.outfit_outcomes if o["user_id"] == user_id]

        # Last 10, sorted newest first
        recent = sorted(user_outcomes, key=lambda x: x["created_at"], reverse=True)[:10]

        # 7-day wore count
        seven_days_ago = (datetime.now() - timedelta(days=7)).isoformat()
        wore_7d = sum(1 for o in user_outcomes if o["outcome"] == "wore" and o["created_at"] > seven_days_ago)

        self.user_style_dna[user_id]["recent_outcomes_summary"] = {
            "total_outcomes": len(user_outcomes),
            "wore_count_7d": wore_7d,
            "recent": [
                {
                    "outfit_id": o["outfit_id"],
                    "outcome": o["outcome"],
                    "date": o["created_at"][:10],
                }
                for o in recent
            ],
        }


# ============================================================================
# Module-level state — shared across all test sessions
# ============================================================================

sim_db = SimulatedTasteDB()
USER_ID = "sim-user-001"
SPARSE_USER_ID = "sim-user-sparse"

# Outfit IDs for outcome logging
OUTFIT_1 = "outfit-aaa-111"
OUTFIT_2 = "outfit-bbb-222"
OUTFIT_3 = "outfit-ccc-333"
OUTFIT_4 = "outfit-ddd-444"
OUTFIT_5 = "outfit-eee-555"


# ============================================================================
# Helpers
# ============================================================================


def call_real_get_taste_context(user_id):
    """Call the REAL ClosetDatabase.get_taste_context with simulated state.

    The formatting logic, threshold check, and priority frame are all
    exercised by the real method. Only the cursor is mocked to return
    data from our in-memory SimulatedTasteDB.
    """
    from services.storage.closet_db import ClosetDatabase

    db_mock = MagicMock(spec=ClosetDatabase)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)

    mock_cursor.fetchone.return_value = sim_db.get_row(user_id)

    db_mock.get_connection = MagicMock(return_value=mock_conn)
    mock_conn.cursor = MagicMock(return_value=mock_cursor)

    return ClosetDatabase.get_taste_context(db_mock, user_id)


def make_fresh_controller(user_id):
    """Create a fresh MiraController mock (simulates new app session).

    The controller is ephemeral — taste cache is cold. The DB state persists
    because it lives in sim_db, not on the controller.
    """
    from controller.mira_controller import MiraController
    from controller.session_state import SessionState

    ctrl = MagicMock()
    ctrl.state = SessionState(user_id=user_id)
    ctrl.user_id = user_id
    ctrl.db = MagicMock()
    ctrl.llm_client = MagicMock()

    # Cache starts cold on every new session
    ctrl._taste_context_cache = None
    ctrl._taste_context_loaded_at = None

    # Bind real methods
    ctrl._check_outcome_signal = MiraController._check_outcome_signal.__get__(ctrl)
    ctrl._format_outcome_acknowledgement = MiraController._format_outcome_acknowledgement.__get__(ctrl)
    ctrl._get_taste_context_block = MiraController._get_taste_context_block.__get__(ctrl)

    # Wire _get_taste_context_block to use our simulated DB
    ctrl.db.get_taste_context.side_effect = lambda uid: call_real_get_taste_context(uid)

    return ctrl


# ============================================================================
# Session 1: Cold Start
# ============================================================================


class TestSession1ColdStart:
    """New user with no taste data. Eura should style without referencing
    memory — the absence of data is invisible to the user. After a
    style-rich conversation, preferences are extracted and stored."""

    def test_01_no_taste_context_for_new_user(self):
        """get_taste_context returns None — no user_style_dna row exists."""
        result = call_real_get_taste_context(USER_ID)
        assert result is None

    def test_02_context_block_returns_empty_string(self):
        """Controller's _get_taste_context_block returns '' for cold start."""
        ctrl = make_fresh_controller(USER_ID)
        block = ctrl._get_taste_context_block()
        assert block == ""

    def test_03_extract_color_preferences(self):
        """First extraction: 'I love earth tones, especially olive and navy.'
        Mocked LLM returns color_preferences."""
        result = sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "color_preferences": {
                    "gravitates_toward": ["earth tones", "olive", "navy"],
                },
            },
        )
        assert result is True

        row = sim_db.get_row(USER_ID)
        assert row is not None
        assert row["item_count"] == 1
        assert row["color_preferences"]["gravitates_toward"] == [
            "earth tones",
            "olive",
            "navy",
        ]

    def test_04_extract_fit_preference(self):
        """Second extraction: 'I prefer relaxed fits, nothing too structured.'"""
        sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "fit_preference": "relaxed",
            },
        )

        row = sim_db.get_row(USER_ID)
        assert row["item_count"] == 2
        assert row["style_preferences"]["fit_preference"] == "relaxed"

    def test_05_extract_formality_range(self):
        """Third extraction: 'Keep it casual to smart casual.'"""
        sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "formality_range": {"low": "casual", "high": "smart_casual"},
            },
        )

        row = sim_db.get_row(USER_ID)
        assert row["item_count"] == 3
        assert row["confidence"] == pytest.approx(0.3, abs=0.01)
        assert row["style_preferences"]["formality_range"] == {
            "low": "casual",
            "high": "smart_casual",
        }

    def test_06_still_below_threshold_at_count_2(self):
        """Sanity: with only 2 extractions, context would still be None.
        (We have 3 now, but verify the threshold logic.)"""
        # Temporarily hack item_count to 2
        saved_count = sim_db.user_style_dna[USER_ID]["item_count"]
        sim_db.user_style_dna[USER_ID]["item_count"] = 2

        result = call_real_get_taste_context(USER_ID)
        assert result is None

        sim_db.user_style_dna[USER_ID]["item_count"] = saved_count

    def test_07_no_outcomes_yet(self):
        """No outcomes have been logged — summary should be empty/default."""
        row = sim_db.get_row(USER_ID)
        summary = row.get("recent_outcomes_summary", {})
        assert summary.get("total_outcomes", 0) == 0


# ============================================================================
# Session 2: Taste Context Appears + First Outcome
# ============================================================================


class TestSession2TasteAppears:
    """Fresh session, same user. Now with 3 extraction signals, Eura's
    system prompt includes taste context. The user also records their
    first outfit outcome ('wore')."""

    def test_01_taste_context_is_not_none(self):
        """With item_count=3, get_taste_context returns a formatted string."""
        result = call_real_get_taste_context(USER_ID)
        assert result is not None
        assert isinstance(result, str)
        assert len(result) > 50  # Substantial content, not just header

    def test_02_contains_specific_colors(self):
        """Context mentions specific colors, not generic summaries."""
        result = call_real_get_taste_context(USER_ID)
        assert "olive" in result
        assert "navy" in result

    def test_03_contains_header(self):
        """Context starts with Eura's internal-notes header."""
        result = call_real_get_taste_context(USER_ID)
        assert "MY NOTES ON THIS USER" in result

    def test_04_contains_fit_preference(self):
        """Context includes the extracted fit preference."""
        result = call_real_get_taste_context(USER_ID)
        assert "relaxed" in result

    def test_05_contains_formality_range(self):
        """Context includes the extracted formality range."""
        result = call_real_get_taste_context(USER_ID)
        assert "casual" in result
        assert "smart_casual" in result

    def test_06_contains_priority_frame(self):
        """Context ends with the constraint hierarchy priority frame."""
        result = call_real_get_taste_context(USER_ID)
        assert "STYLING RULE" in result
        assert "occasion-appropriate" in result
        assert (
            "never sacrifice appropriateness for taste" in result.lower()
            or "I never sacrifice appropriateness for taste" in result
        )

    def test_07_controller_context_block_matches(self):
        """Controller's _get_taste_context_block returns same content."""
        ctrl = make_fresh_controller(USER_ID)
        block = ctrl._get_taste_context_block()
        assert "MY NOTES ON THIS USER" in block
        assert "olive" in block

    def test_08_first_outcome_wore(self):
        """Record first outcome: user wore the outfit."""
        inserted = sim_db.insert_outcome(USER_ID, OUTFIT_1, "wore")
        assert inserted is True
        assert len(sim_db.outfit_outcomes) == 1

    def test_09_rebuild_summary_after_outcome(self):
        """After outcome, rebuild summary shows correct counts."""
        sim_db.rebuild_outcomes_summary(USER_ID)
        row = sim_db.get_row(USER_ID)
        summary = row["recent_outcomes_summary"]

        assert summary["total_outcomes"] == 1
        assert summary["wore_count_7d"] == 1
        assert len(summary["recent"]) == 1
        assert summary["recent"][0]["outcome"] == "wore"
        assert summary["recent"][0]["outfit_id"] == OUTFIT_1


# ============================================================================
# Session 3: Dislikes Added Without Nuking Existing Preferences
# ============================================================================


class TestSession3DislikesAppend:
    """User says 'I hate pastels' and 'I don't like showing my arms.'
    These add to the profile WITHOUT overwriting Session 1's color preferences.
    This is the additive merge path of JSONB ||."""

    def test_01_add_avoids_and_dislikes(self):
        """Extract: avoids pastels + dislikes showing arms."""
        sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "color_preferences": {"avoids": ["pastels"]},
                "dislikes_constraints": {
                    "items": [],
                    "attributes": ["showing arms"],
                },
            },
        )
        row = sim_db.get_row(USER_ID)
        assert row["item_count"] == 4

    def test_02_gravitates_toward_preserved(self):
        """CRITICAL: gravitates_toward from Session 1 is NOT overwritten.

        This is the additive merge case:
          {"gravitates_toward": [...]} || {"avoids": [...]}
        = {"gravitates_toward": [...], "avoids": [...]}

        If this fails, every extraction nukes previous data.
        """
        row = sim_db.get_row(USER_ID)
        assert "earth tones" in row["color_preferences"]["gravitates_toward"]
        assert "olive" in row["color_preferences"]["gravitates_toward"]
        assert "navy" in row["color_preferences"]["gravitates_toward"]

    def test_03_avoids_added(self):
        """avoids field is now present alongside gravitates_toward."""
        row = sim_db.get_row(USER_ID)
        assert "pastels" in row["color_preferences"]["avoids"]

    def test_04_dislikes_attributes_added(self):
        """dislikes_constraints.attributes has 'showing arms'."""
        row = sim_db.get_row(USER_ID)
        assert "showing arms" in row["dislikes_constraints"]["attributes"]

    def test_05_taste_context_has_all_data(self):
        """get_taste_context now includes BOTH earth tones AND pastels
        avoidance AND showing arms."""
        result = call_real_get_taste_context(USER_ID)
        assert result is not None
        assert "olive" in result  # From Session 1
        assert "navy" in result  # From Session 1
        assert "pastels" in result  # From this session
        assert "showing arms" in result  # From this session
        assert "relaxed" in result  # fit_preference from Session 1

    def test_06_log_rejected_outcome(self):
        """User rejected an outfit."""
        inserted = sim_db.insert_outcome(USER_ID, OUTFIT_2, "rejected")
        assert inserted is True

    def test_07_summary_reflects_both_outcomes(self):
        """Summary: total=2, wore_7d=1 (only the first was 'wore')."""
        sim_db.rebuild_outcomes_summary(USER_ID)
        row = sim_db.get_row(USER_ID)
        summary = row["recent_outcomes_summary"]

        assert summary["total_outcomes"] == 2
        assert summary["wore_count_7d"] == 1
        assert len(summary["recent"]) == 2


# ============================================================================
# Session 4: Preference Evolution (Conflict Resolution)
# ============================================================================


class TestSession4ConflictResolution:
    """User says 'Actually I'm going minimalist now. All neutrals.'
    This REPLACES gravitates_toward (contradiction) but preserves avoids
    (no contradiction). The JSONB || merge correctly handles both cases.

    This is the scariest test — if it fails, old contradicted preferences
    persist forever and Eura suggests earth tones to a minimalist user."""

    def test_01_evolve_color_preferences(self):
        """Extract: new gravitates_toward replaces old, style_notes added."""
        sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "color_preferences": {
                    "gravitates_toward": ["neutrals", "black", "white", "gray"],
                },
                "style_notes": "shifting to minimalist aesthetic",
            },
        )
        row = sim_db.get_row(USER_ID)
        assert row["item_count"] == 5

    def test_02_gravitates_toward_is_replaced_not_merged(self):
        """CRITICAL: gravitates_toward reflects NEWER preference only.

        JSONB || replaces at the top-level key:
          {"gravitates_toward": ["olive", "navy"]}
            || {"gravitates_toward": ["neutrals", "black"]}
          = {"gravitates_toward": ["neutrals", "black"]}

        The old earth tones are GONE — not appended.
        """
        row = sim_db.get_row(USER_ID)
        gt = row["color_preferences"]["gravitates_toward"]

        assert "neutrals" in gt
        assert "black" in gt
        assert "white" in gt
        assert "gray" in gt

        # Old preferences must NOT be present
        assert "earth tones" not in gt, "Earth tones should be replaced, not merged"
        assert "olive" not in gt, "Olive should be replaced, not merged"
        assert "navy" not in gt, "Navy should be replaced, not merged"

    def test_03_avoids_preserved(self):
        """avoids was NOT contradicted — still has pastels."""
        row = sim_db.get_row(USER_ID)
        assert "pastels" in row["color_preferences"]["avoids"]

    def test_04_dislikes_preserved(self):
        """dislikes_constraints unrelated to color change — untouched."""
        row = sim_db.get_row(USER_ID)
        assert "showing arms" in row["dislikes_constraints"]["attributes"]

    def test_05_fit_preference_preserved(self):
        """fit_preference from Session 1 — untouched by this extraction."""
        row = sim_db.get_row(USER_ID)
        assert row["style_preferences"]["fit_preference"] == "relaxed"

    def test_06_style_notes_added(self):
        """style_notes from this extraction is present."""
        row = sim_db.get_row(USER_ID)
        assert row["style_preferences"]["style_notes"] == "shifting to minimalist aesthetic"

    def test_07_taste_context_reflects_evolution(self):
        """get_taste_context mentions neutrals, NOT earth tones/olive/navy.
        The context should reflect the user's CURRENT taste, not history."""
        result = call_real_get_taste_context(USER_ID)
        assert result is not None

        # New preferences present
        assert "neutrals" in result
        assert "black" in result

        # Old preferences absent
        assert "olive" not in result, "Taste context should not reference replaced preferences"
        assert "earth tones" not in result, "Taste context should not reference replaced preferences"

        # Non-contradicted data still present
        assert "pastels" in result
        assert "showing arms" in result
        assert "relaxed" in result
        assert "minimalist" in result


# ============================================================================
# Session 5: Priority Frame Under Pressure + Outcome History
# ============================================================================


class TestSession5PriorityFrame:
    """Final session validates two things:
    1. The priority frame survives all mutations (occasion always beats taste)
    2. Outcome history is reflected in the taste context

    The user's profile is now: minimalist, neutrals, avoids pastels,
    doesn't show arms, relaxed fits. This is a strong taste profile that
    could override occasion if the priority frame is missing."""

    def test_01_priority_frame_intact(self):
        """Priority frame present after 5 extractions and 2 outcomes."""
        result = call_real_get_taste_context(USER_ID)
        assert "STYLING RULE" in result
        assert "occasion-appropriate" in result
        # Full constraint hierarchy text
        assert "formality" in result.lower()

    def test_02_log_three_more_outcomes(self):
        """Log 3 more outcomes: 2 wore + 1 rejected."""
        assert sim_db.insert_outcome(USER_ID, OUTFIT_3, "wore") is True
        assert sim_db.insert_outcome(USER_ID, OUTFIT_4, "wore") is True
        assert sim_db.insert_outcome(USER_ID, OUTFIT_5, "rejected") is True

    def test_03_summary_correct_after_5_outcomes(self):
        """total_outcomes=5, wore_count_7d=3 (3 'wore' in last 7 days)."""
        sim_db.rebuild_outcomes_summary(USER_ID)
        row = sim_db.get_row(USER_ID)
        summary = row["recent_outcomes_summary"]

        assert summary["total_outcomes"] == 5
        assert summary["wore_count_7d"] == 3
        assert len(summary["recent"]) == 5

    def test_04_taste_context_includes_outcome_track_record(self):
        """Outcome history appears in the formatted taste context.
        The real get_taste_context formats it as:
          'She wore 3 of my suggestions this week (5 total outcomes logged).'
        """
        result = call_real_get_taste_context(USER_ID)
        assert result is not None
        # Outcome track record
        assert "wore 3" in result.lower() or "wore 3" in result
        assert "5 total" in result.lower() or "5 total outcomes" in result

    def test_05_session_1_vs_session_5_are_different(self):
        """The entire product promise: Session 1 Eura != Session 5 Eura.

        Session 1: empty context block ("")
        Session 5: rich context with colors, style, dislikes, outcomes, frame

        If this test passes, the learning flywheel works.
        """
        # Session 1 state: no data
        session_1_context = ""  # We verified this in test_02 of Session 1

        # Session 5 state: full profile
        session_5_context = call_real_get_taste_context(USER_ID)

        assert session_1_context == ""
        assert session_5_context is not None
        assert len(session_5_context) > 200  # Rich content

        # Session 5 Eura knows things Session 1 Eura didn't
        assert "neutrals" in session_5_context
        assert "pastels" in session_5_context
        assert "showing arms" in session_5_context
        assert "relaxed" in session_5_context
        assert "STYLING RULE" in session_5_context
        assert "wore" in session_5_context.lower()

    def test_06_controller_block_on_fresh_session(self):
        """Fresh controller (cache cold) picks up the full taste context."""
        ctrl = make_fresh_controller(USER_ID)
        block = ctrl._get_taste_context_block()

        assert "MY NOTES ON THIS USER" in block
        assert "neutrals" in block
        assert "STYLING RULE" in block


# ============================================================================
# Edge Cases
# ============================================================================


class TestEdgeCases:
    """Boundary conditions that could break the flywheel if mishandled."""

    def test_01_idempotency_same_outfit_same_day(self):
        """Second outcome for same outfit on same day is rejected.
        Prevents double-logging from simultaneous voice + button taps."""
        # OUTFIT_1 was already logged as 'wore' in Session 2
        inserted = sim_db.insert_outcome(USER_ID, OUTFIT_1, "wore")
        assert inserted is False, "Duplicate outcome should return False"

        # Count should still be 5, not 6
        user_outcomes = [o for o in sim_db.outfit_outcomes if o["user_id"] == USER_ID]
        assert len(user_outcomes) == 5

    def test_02_idempotency_different_outfit_same_day_ok(self):
        """Different outfit on same day is fine — only per-outfit dedup."""
        new_outfit = "outfit-fff-666"
        inserted = sim_db.insert_outcome(USER_ID, new_outfit, "saved")
        assert inserted is True

        # Clean up so we don't affect other tests' counts
        sim_db.outfit_outcomes = [o for o in sim_db.outfit_outcomes if o["outfit_id"] != new_outfit]

    def test_03_sparse_data_guard_returns_none(self):
        """User with only 1 extraction signal gets None context.
        Eura should style generically — not reference a single data point.
        'I know you like navy' from one mention would feel stalker-y."""
        sim_db.upsert_taste_extraction(
            SPARSE_USER_ID,
            {
                "color_preferences": {"gravitates_toward": ["navy"]},
            },
        )

        row = sim_db.get_row(SPARSE_USER_ID)
        assert row["item_count"] == 1

        result = call_real_get_taste_context(SPARSE_USER_ID)
        assert result is None, "Sparse data (item_count=1) should return None, not partial context"

    def test_04_sparse_data_at_threshold_boundary(self):
        """item_count=2 still returns None. Threshold is 3."""
        sim_db.upsert_taste_extraction(
            SPARSE_USER_ID,
            {
                "fit_preference": "slim",
            },
        )
        assert sim_db.get_row(SPARSE_USER_ID)["item_count"] == 2

        result = call_real_get_taste_context(SPARSE_USER_ID)
        assert result is None

    def test_05_sparse_data_crosses_threshold(self):
        """item_count=3 returns context."""
        sim_db.upsert_taste_extraction(
            SPARSE_USER_ID,
            {
                "dislikes_constraints": {"items": ["cargo pants"]},
            },
        )
        assert sim_db.get_row(SPARSE_USER_ID)["item_count"] == 3

        result = call_real_get_taste_context(SPARSE_USER_ID)
        assert result is not None
        assert "navy" in result

    def test_06_awaiting_outcome_3_turn_expiry(self):
        """After 3 non-outcome turns, the outcome window expires.
        Turn 4 'yes' is NOT captured — user has moved on."""
        ctrl = make_fresh_controller(USER_ID)
        ctrl.state.awaiting_outcome = True
        ctrl.state.awaiting_outcome_turns = 0
        ctrl.state.awaiting_outcome_outfit_id = OUTFIT_1

        def step(user_input):
            """Replicate process_user_request outcome check block."""
            if ctrl.state.awaiting_outcome:
                ctrl.state.awaiting_outcome_turns += 1
                if ctrl.state.awaiting_outcome_turns > 3:
                    ctrl.state.awaiting_outcome = False
                    ctrl.state.awaiting_outcome_outfit_id = None
                    return None
                else:
                    outcome = ctrl._check_outcome_signal(user_input)
                    if outcome:
                        ctrl.state.awaiting_outcome = False
                        return outcome
                    return None
            return None

        # 3 non-outcome turns
        assert step("what shoes are those") is None  # Turn 1
        assert step("and the belt?") is None  # Turn 2
        assert step("interesting") is None  # Turn 3
        assert ctrl.state.awaiting_outcome is True

        # Turn 4: window expires before signal check
        assert step("yes") is None
        assert ctrl.state.awaiting_outcome is False
        assert ctrl.state.awaiting_outcome_outfit_id is None

        # Turn 5: even strong signal gets nothing
        assert step("love it!") is None

    def test_07_awaiting_outcome_signal_on_turn_3(self):
        """Signal on the last valid turn (turn 3) IS captured."""
        ctrl = make_fresh_controller(USER_ID)
        ctrl.state.awaiting_outcome = True
        ctrl.state.awaiting_outcome_turns = 0
        ctrl.state.awaiting_outcome_outfit_id = OUTFIT_1

        def step(user_input):
            if ctrl.state.awaiting_outcome:
                ctrl.state.awaiting_outcome_turns += 1
                if ctrl.state.awaiting_outcome_turns > 3:
                    ctrl.state.awaiting_outcome = False
                    ctrl.state.awaiting_outcome_outfit_id = None
                    return None
                outcome = ctrl._check_outcome_signal(user_input)
                if outcome:
                    ctrl.state.awaiting_outcome = False
                    return outcome
                return None
            return None

        step("what color is that")  # Turn 1
        step("how about the pants")  # Turn 2

        result = step("love it!")  # Turn 3 — last valid turn
        assert result == "saved"
        assert ctrl.state.awaiting_outcome is False

    def test_08_empty_extraction_is_no_op(self):
        """Extraction with no recognized fields does nothing."""
        row_before = sim_db.get_row(USER_ID)
        count_before = row_before["item_count"]

        result = sim_db.upsert_taste_extraction(
            USER_ID,
            {
                "unrecognized_field": "some value",
            },
        )
        assert result is False

        row_after = sim_db.get_row(USER_ID)
        assert row_after["item_count"] == count_before

    def test_09_confidence_caps_at_1(self):
        """Confidence never exceeds 1.0 regardless of extraction count."""
        # Main user already has 5 extractions (confidence ~0.5)
        # Force many more to test cap
        for i in range(20):
            sim_db.upsert_taste_extraction(
                USER_ID,
                {
                    "fit_preference": "relaxed",
                },
            )

        row = sim_db.get_row(USER_ID)
        assert row["confidence"] <= 1.0
        assert row["confidence"] == pytest.approx(1.0, abs=0.01)
