"""
2026-05-27 — Fix 18 regression coverage: select_knowledge default max_entries.

Three rounds of prompt-only density rules failed to keep knowledge-heavy
turns under 4 sentences; Haiku used every entry it was given. The structural
fix is to give it fewer — default max_entries dropped 5 → 3. Entries stay
sorted descending by relevance so the cut removes the weakest matches.

This file pins:
  - the default value (catches a silent bump back to 5)
  - that the runtime cap actually limits the return length
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.fashion.knowledge_selector import select_knowledge


def test_select_knowledge_default_max_entries_is_three():
    """If someone bumps the default back to 5, this breaks loudly. Re-run
    the density measurement (or the offending 4 inputs from Round 3) before
    relaxing the cap."""
    sig = inspect.signature(select_knowledge)
    default = sig.parameters["max_entries"].default
    assert default == 3, (
        f"select_knowledge default max_entries was bumped to {default}. "
        f"Three rounds of prompt-only density rules failed at 5; re-validate "
        f"response-length compliance before raising the default."
    )


def test_select_knowledge_respects_explicit_max_entries():
    """An explicit max_entries argument still wins — tests that need the
    larger budget for retrieval coverage can opt in."""
    # Non-empty transcript so the trend keyword path fires.
    selected = select_knowledge(
        {"transcript": "Is gorpcore dead?", "modality": "voice"},
        max_entries=1,
    )
    assert len(selected) <= 1
