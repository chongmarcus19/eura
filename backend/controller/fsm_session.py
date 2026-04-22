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

    Instantiated per session on MiraController via init_fsm().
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
    # MiraController exposes it via @property. SessionState does NOT store a copy.
    camera_active: bool = False

    # Escalation tracking — set-based, not sequence-based.
    # Eura offers each layer at most once per session.
    escalation_offered: set = field(default_factory=set)
    escalation_declined: set = field(default_factory=set)

    # Occasion context (set when user mentions an occasion)
    occasion: Optional[str] = None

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
            self.occasion = occasion
        if questions is not None:
            self.in_session_state["open_questions"] = questions
        if new_items_seen:
            self.in_session_state["items_seen_new"].extend(new_items_seen)
