"""Cached MiraController instances, keyed on (user_id, modality).

Why keyed on modality: `modality` is fixed at `MiraController.__init__`
(mira_controller.py:173) — it is NOT a per-message argument. A pool keyed on
user_id alone would silently replay an earlier modality and break Axis-2
voice-density checks. So a "voice" and a "text" controller for the same user
are distinct pool entries.

Why invalidation matters: `MiraController` caches Tier-1 memory and the enriched
user profile per instance. After `set_profile`/`reset` mutates the DB row, any
live controller holds stale in-memory state pointing at the old data. Callers
MUST `invalidate(user_id)` before/after seeding so the next `send_message`
builds a fresh controller that reloads from the DB.
"""

from __future__ import annotations

from controller.mira_controller import MiraController


class ControllerPool:
    def __init__(self) -> None:
        # (user_id, modality) -> MiraController
        self._pool: dict[tuple[str, str], MiraController] = {}

    def get(self, user_id: str, modality: str) -> MiraController:
        """Return a cached controller for (user_id, modality), creating it lazily.

        `user_id` is the resolved DB UUID, not the slug — the controller loads
        its state from the DB by this id.
        """
        key = (user_id, modality)
        controller = self._pool.get(key)
        if controller is None:
            controller = MiraController(user_id=user_id, modality=modality)
            controller.init_fsm()
            self._pool[key] = controller
        return controller

    def invalidate(self, user_id: str) -> int:
        """Evict every cached controller for this user across all modalities.

        Returns the number of entries evicted. Call this before mutating the
        user's DB row so stale in-memory FSM / Tier-1 state can't leak into the
        next turn.
        """
        keys = [k for k in self._pool if k[0] == user_id]
        for k in keys:
            drop = getattr(self._pool[k], "_drop_pending_shop", None)
            if callable(drop):
                drop()  # board #20 — cancel an in-flight background shop search before evicting
            del self._pool[k]
        return len(keys)

    def active_modalities(self, user_id: str) -> list[str]:
        """Modalities with a live controller for this user (for inspect_state)."""
        return [k[1] for k in self._pool if k[0] == user_id]

    def peek(self, user_id: str) -> MiraController | None:
        """Return any live controller for this user (for reading FSM state),
        or None if no session is active. Prefers a 'voice' controller."""
        for modality in ("voice", "text"):
            controller = self._pool.get((user_id, modality))
            if controller is not None:
                return controller
        for k, controller in self._pool.items():
            if k[0] == user_id:
                return controller
        return None
