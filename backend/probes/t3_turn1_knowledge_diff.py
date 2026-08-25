"""T3 part 1 — what changed in turn-1 knowledge selection, measured rather than assumed.

Setting `fsm.occasion` before the handler runs makes the occasion visible to every
reader on turn 1. `services/fashion/knowledge_selector` is one of them: it anchors
directive entries on the occasion, so turn-1 knowledge injection changes for every run
that names an occasion the corpus has vocabulary for.

CD's review asked for this diff before anything builds on the change. This runs the
selector twice on each persona's real opening turn — once with occasion=None (the old
behaviour: the classifier's extraction had not reached the FSM yet) and once with the
occasion the turn actually names — and prints the entry ids that changed.

No model calls, no DB. Pure selector.

    backend/.venv311/bin/python -m probes.t3_turn1_knowledge_diff
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.occasion_state import mentioned_occasions  # noqa: E402
from services.fashion.knowledge_selector import select_knowledge  # noqa: E402
from services.fashion.knowledge_store import get_entries  # noqa: E402

#: The five personas' opening turns, as the packs actually phrase them, plus the two
#: floor shapes this round added. `taste` is the persona's lane, which the selector
#: reads for taste-conditional entries.
#: The fourth column is what the CLASSIFIER extracts — the fallback source the
#: controller uses when the utterance registers nothing. `workwear`'s real opening turn
#: is the case that needs it: "interview monday, first office job" carries no
#: introduction frame, so `mentioned_occasions` returns nothing and the classifier is
#: the only source the turn has.
OPENERS: list[tuple[str, str, str, str]] = [
    ("smoke_jordan", "classic", "hey, got drinks with friends tonight — what should i wear", "drinks"),
    ("streetwear", "streetwear", "i've got a funeral service on saturday — what should i wear", "a funeral"),
    ("old_money", "quiet luxury", "i've got a client dinner on thursday — what should i wear", "client dinner"),
    ("rugged_casual", "rugged", "got a birthday dinner friday, what should i wear", "birthday dinner"),
    ("workwear", "workwear", "interview monday, first office job. what should i wear", "a job interview"),
]


def _ids(entries) -> list[str]:
    return [str(e.get("id") or e.get("entry_id") or e.get("title") or "?") for e in entries or []]


def main() -> int:
    entries = get_entries()
    print(f"corpus: {len(entries)} entries\n")
    total_changed = 0
    for persona, taste, opener, classified in OPENERS:
        # The controller's own resolution: the utterance first, the classifier second.
        occasion = (mentioned_occasions(opener) or [None])[0] or classified
        base_ctx = {
            "transcript": opener,
            "current_state": "idle",
            "taste_identity": {"synthesized_anchor": taste, "confidence": 0.8},
            "intent": "fashion_question",
            "modality": "voice",
        }
        before = _ids(select_knowledge({**base_ctx, "occasion": None}, entries))
        after = _ids(select_knowledge({**base_ctx, "occasion": occasion}, entries))
        added = [i for i in after if i not in before]
        dropped = [i for i in before if i not in after]
        total_changed += len(added) + len(dropped)
        src = "utterance" if mentioned_occasions(opener) else "classifier"
        print(f"--- {persona}  occasion={occasion!r}  source={src}")
        print(f"    before : {before}")
        print(f"    after  : {after}")
        print(f"    +{len(added)} {added}   -{len(dropped)} {dropped}\n")
    print(f"total entry-slot changes across five personas: {total_changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
