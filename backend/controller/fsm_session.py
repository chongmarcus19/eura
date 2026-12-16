"""
FSM Session Layer for Eura coaching.

10-state coaching FSM — transport states (LISTENING, SPEAKING, PROCESSING)
are intentionally excluded. Those are Hume EVI's domain. The coaching layer
can't observe speech events and shouldn't try.

Transitions fire on intent classification (which we own), not on speech
lifecycle events (which we don't).

Composes with SessionState (not a replacement). SessionState tracks per-flow
state (generation history, frames, reference images). FSMSession tracks
session-lifecycle state (coaching modes, camera toggle, escalation).
"""

from enum import Enum
from dataclasses import dataclass, field
from typing import Optional
import time
import uuid


class EuraState(Enum):
    """Coaching-only states. No transport states."""

    IDLE = "idle"  # Between turns, waiting for next input
    COACHING_CLOTHING = "coaching_clothing"
    COACHING_ACCESSORIES = "coaching_accessories"  # includes scent (merged)
    COACHING_GROOMING = "coaching_grooming"
    BUILDING_OUTFIT = "building_outfit"  # includes trip/packing context (merged)
    RESEARCHING = "researching"
    SWIPING = "swiping"
    WAITING = "waiting"  # Eura suggested swap, user is changing
    SLEEP = "sleep"  # User chose quiet or 60s timeout
    ENDED = "ended"


# Escalation layers — offered as a SET, not a fixed sequence.
# The order here is a default suggestion, not a constraint.
ESCALATION_LAYERS = [
    "clothing",
    "shoes",
    "watch_jewelry",
    "accessories",
    "grooming",
    "scent",
]


@dataclass
class FSMSession:
    """
    Session-level state machine for Eura coaching.

    Instantiated per session on EuraController via init_fsm().
    camera_active is the SINGLE SOURCE OF TRUTH for Voice Mode vs Camera Mode.
    """

    user_id: str
    state: EuraState = EuraState.IDLE
    previous_state: Optional[EuraState] = None
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    session_start: float = field(default_factory=time.monotonic)
    last_activity: float = field(default_factory=time.monotonic)

    # Voice Mode is default (camera_active=False).
    # THIS IS THE SINGLE SOURCE OF TRUTH for camera state.
    # EuraController exposes it via @property. SessionState does NOT store a copy.
    camera_active: bool = False

    # Escalation tracking — set-based, not sequence-based.
    # Eura offers each layer at most once per session.
    escalation_offered: set = field(default_factory=set)
    escalation_declined: set = field(default_factory=set)

    # Occasion context (set when user mentions an occasion)
    occasion: Optional[str] = None
    # WHEN the active occasion was last set, as a monotonic clock reading. `occasion` itself is
    # sticky for the whole session by design ("an occasion raised in turn 1 is still nameable at
    # turn 8"), which is right for naming it and wrong for deciding whether the CURRENT question
    # is about it. Readers that need "is this occasion still the live subject" — the closet-context
    # gate in chat_handlers — need the age, not the value.
    occasion_set_at: Optional[float] = None

    # In-session state — updated each turn
    in_session_state: dict = field(
        default_factory=lambda: {
            "items_mentioned": [],
            "decisions_made": [],
            "open_questions": [],
            "items_seen_new": [],  # passively detected, not yet confirmed
            # Phase A §2.6 — first-session consultation capture.
            # consultation_offered: the gate has fired this session (opener
            #   is in the prompt context; Eura will raise it naturally).
            # consultation_response: the verbatim user turn after the offer,
            #   or None. Read at session-end and fed to the taste-identity
            #   extractor as consultation_response_transcript.
            "consultation_offered": False,
            "consultation_response": None,
            # A6 (2026-08-22) — per-item conversation state, keyed by the garment key
            # `controller.item_state` derives. SEPARATE from `items_mentioned` above,
            # which is fed only from handler `data["items"]` and is therefore empty on
            # essentially every live coaching turn (the live coaching handlers never
            # return that key). This one is fed from the utterances themselves.
            "item_state": {},
            # The item keys Eura put on the table LAST turn — the referent for a bare
            # "that works" or "nah, not those" this turn.
            "eura_proposed_last_turn": [],
            # A7 — every occasion this session has raised, each with its own status.
            # `occasion` above stays the ACTIVE one so existing readers (including the
            # A9 floor gate) are untouched; this is where the second one lives, which
            # is what it never had.
            "occasions": [],
        }
    )

    # Transitions fire on intent classification only — no transport states.
    # IDLE is the hub: every coaching/action state can return to IDLE,
    # and IDLE can reach any coaching/action state.
    VALID_TRANSITIONS = {
        EuraState.IDLE: [
            EuraState.COACHING_CLOTHING,
            EuraState.COACHING_ACCESSORIES,
            EuraState.COACHING_GROOMING,
            EuraState.BUILDING_OUTFIT,
            EuraState.RESEARCHING,
            EuraState.SWIPING,
            EuraState.SLEEP,
            EuraState.ENDED,
        ],
        EuraState.COACHING_CLOTHING: [
            EuraState.COACHING_ACCESSORIES,
            EuraState.BUILDING_OUTFIT,
            EuraState.RESEARCHING,
            EuraState.SWIPING,
            EuraState.WAITING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.COACHING_ACCESSORIES: [
            EuraState.COACHING_GROOMING,
            EuraState.COACHING_CLOTHING,
            EuraState.WAITING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.COACHING_GROOMING: [
            EuraState.COACHING_CLOTHING,
            EuraState.WAITING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.BUILDING_OUTFIT: [
            EuraState.COACHING_CLOTHING,
            EuraState.RESEARCHING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.RESEARCHING: [
            EuraState.BUILDING_OUTFIT,
            EuraState.COACHING_CLOTHING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.SWIPING: [
            EuraState.COACHING_CLOTHING,
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.WAITING: [
            EuraState.COACHING_CLOTHING,
            EuraState.COACHING_ACCESSORIES,
            EuraState.COACHING_GROOMING,
            EuraState.IDLE,
            EuraState.SLEEP,
            EuraState.ENDED,
        ],
        EuraState.SLEEP: [
            EuraState.IDLE,
            EuraState.ENDED,
        ],
        EuraState.ENDED: [],
    }

    def transition(self, new_state: EuraState) -> bool:
        """Attempt a state transition. Returns True if valid, False if rejected."""
        if new_state in self.VALID_TRANSITIONS.get(self.state, []):
            self.previous_state = self.state
            self.state = new_state
            self.last_activity = time.monotonic()
            return True
        return False

    def can_escalate_to(self, layer: str) -> bool:
        """Check if this layer hasn't been offered or declined yet this session."""
        return layer not in self.escalation_offered and layer not in self.escalation_declined

    def offer_escalation(self, layer: str):
        """Mark a layer as offered this session."""
        self.escalation_offered.add(layer)

    def decline_escalation(self, layer: str):
        """Mark a layer as declined this session. Every 'no' is a taste signal."""
        self.escalation_declined.add(layer)

    def is_timeout(self, seconds: int = 60) -> bool:
        """Check if session has been inactive for the given duration."""
        return time.monotonic() - self.last_activity > seconds

    def set_camera(self, active: bool):
        """Toggle between Voice Mode (False) and Camera Mode (True)."""
        self.camera_active = active

    def update_in_session_state(
        self,
        items=None,
        decisions=None,
        occasion=None,
        questions=None,
        new_items_seen=None,
    ):
        """Update in-session tracking state."""
        if items:
            self.in_session_state["items_mentioned"].extend(items)
        if decisions:
            self.in_session_state["decisions_made"].extend(decisions)
        if occasion:
            # A7 — the registry remembers the ones that came before, so a second
            # occasion raised in turn 1 is still nameable at turn 8. Overwriting a
            # single slot is how "That dinner's going to go well" got said about an
            # outfit that was never assembled.
            from controller.occasion_state import find, register, split_occasions

            # A FLOOR OCCASION IS NOT DISPLACED BY AN INFERRED ONE.
            #
            # `occasion` is the ACTIVE one and every reader means "what are we working
            # on right now" — including the A9 floor gate, which is why this matters
            # more than it looks. Live: on an INTERVIEW turn the classifier inferred
            # an occasion called "work" from garment context, it became active for one
            # turn, and the interview floor was OFF for the length of it. The gate did
            # not misjudge; it was looking at the wrong occasion. It happened not to
            # cost anything because that turn was a rejection rather than a below-floor
            # acceptance — it would cost something on the turn where it counts.
            #
            # So a NEW occasion may only take over when the one it is replacing has no
            # floor, or when it is one the user has actually raised (already registered
            # — an explicit mention or a steer put it there). Otherwise it is recorded
            # and the active occasion stands. Explicit user steering is unaffected: the
            # controller sets `fsm.occasion` directly for that.
            from prompts.eura_coaching_system import _occasion_has_floor

            _registry = self.in_session_state.get("occasions") or []
            _row = find(_registry, occasion)
            _already_raised = _row is not None
            # AN OCCASION DOES NOT RENAME ITSELF MID-SESSION (board #22 finding 6). The
            # classifier returned "date" one turn and "date night" the next, and
            # `active_occasion` flipped between them across turns. They are the SAME
            # event — `find` already resolves them to one registry row — so keep the
            # name that row was registered under rather than the variant that arrived.
            # A floor occasion renaming itself is the mechanism defect 5 fixed once.
            if _already_raised:
                # ALWAYS the registered name, never the variant that just arrived —
                # including when they already agree. An earlier draft corrected only a
                # MISMATCH, and the very next `elif` overwrote it straight back.
                self.occasion = _row.name
                self.occasion_set_at = time.monotonic()
            elif not self.occasion or not _occasion_has_floor(self.occasion):
                self.occasion = occasion
                self.occasion_set_at = time.monotonic()
            # THE CLASSIFIER MAY SET THE ACTIVE OCCASION BUT MAY NOT ADD A SECOND ROW.
            #
            # Protecting the ACTIVE slot was not enough: the registry still took the
            # phantom, and the registry is what the A7 completion gate reads. A live
            # rejection run registered an inferred "work" alongside "important client
            # meeting tomorrow" and then FAILED for closing with "work" unresolved —
            # an occasion the user never raised.
            #
            # Registration from the UTTERANCE (`mentioned_occasions`, in the
            # controller) is the trustworthy path and is unaffected; that is what
            # carries a genuine second occasion. This path only refreshes what is
            # already there.
            if _registry and not _already_raised:
                self.in_session_state["occasions"] = _registry
                return

            #
            # Registered HERE rather than in the controller because this is the single
            # funnel every occasion arrives through (the classifier's params, and the
            # handler's data.occasion fallback both land here). turn=0: this layer has
            # no turn counter, and nothing in A7 gates on first_turn — the controller
            # stamps `last_turn` when it advances a status.
            self.in_session_state["occasions"] = register(
                self.in_session_state.get("occasions") or [],
                split_occasions(occasion),
                0,
            )
        if questions is not None:
            self.in_session_state["open_questions"] = questions
        if new_items_seen:
            self.in_session_state["items_seen_new"].extend(new_items_seen)
