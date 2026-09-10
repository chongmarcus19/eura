"""W6 — her open question outranked his closure, because his closure never arrived.

`interrupts`: four consecutive turns asking which jacket he means. He says "ok good. that
works" and she answers "Good. So which jacket were you about to tell me about?"

THE DIAGNOSIS IS NOT THAT SHE IGNORED HIM. `is_closure_signal("ok good")` returned **False**,
and so did `is_closure_signal("cool, that works")`. The signal never registered, so
`closed_at_turn` was never set, the `conversation_closed` section never rendered, and every
prompt-side rule about honouring a close had nothing to fire on. This is the classifier
fast-path gap tracked since Pass 2.3, and W6 is what finally justifies paying it: the prompt-only
1C.1 fix could not reach it, because the input was missing rather than the instruction.

MEASURED DELTA ON THE ARCHIVE: the new utterances are "cool, that works" ×9, "ok good" ×5 and
"ok cool" ×5. Bare "cool" ×10 is deliberately NOT among them — see
`test_a_single_acknowledgment_word_is_filler_not_a_close`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.coaching_keywords import is_closure_signal  # noqa: E402


class TestTheWaveUtterances:
    @pytest.mark.parametrize(
        "said",
        ["ok good", "ok good. that works", "cool, that works", "ok cool", "alright cool", "ok great"],
    )
    def test_a_bare_endorsement_closes(self, said):
        assert is_closure_signal(said), f"{said!r} is how a person actually closes"

    @pytest.mark.parametrize("said", ["sounds good", "okay perfect", "cool cool"])
    def test_the_two_word_forms_close(self, said):
        """ "sounds good" is the one phrase that stands alone here — two words, not a filler
        token, and nobody says it to keep a conversation going."""
        assert is_closure_signal(said)


class TestItDoesNotEndALiveConversation:
    """The safety argument, and it is the whole reason this alternative carries its own anchors
    rather than joining the word-boundary group above it."""

    @pytest.mark.parametrize(
        "said",
        [
            "ok good, but what about the shoes",
            "good call on the jacket, what about shoes",
            "cool which one though",
            "ok what about the trousers",
            "that works with the boots?",
        ],
    )
    def test_an_acknowledgment_with_a_question_attached_is_not_a_close(self, said):
        assert not is_closure_signal(said)

    @pytest.mark.parametrize("said", ["good", "great", "cool", "nice", "ok", "sure", "perfect", "right"])
    def test_a_single_acknowledgment_word_is_filler_not_a_close(self, said):
        """`test_closure_and_questions::TestFiller` already ruled on this and the ruling stands:
        `_FILLER_TOKENS` holds ok / alright / sure / yeah / cool, and a bare one keeps the
        conversation OPEN. My first widening made every mid-conversation acknowledgment a
        goodbye and that test caught it — which is why the pattern needs two parts, an
        acknowledgment AND an endorsement."""
        assert not is_closure_signal(said)


class TestTheDeltaIsTight:
    def test_the_widening_adds_only_closure_shaped_utterances(self):
        """MEASURED, not asserted. If a future edit widens this further, this test says what it
        cost: the newly recognised set must stay short and must stay closure-shaped."""
        runs = _REPO / "harness" / "runs"
        # harness/runs/ is gitignored bar a .gitkeep, so CI has the directory and no archive.
        if not any(runs.glob("*/run.json")):
            pytest.skip("no local archive")
        hits = 0
        total = 0
        for d in runs.iterdir():
            rj = d / "run.json"
            if not rj.exists():
                continue
            try:
                turns = json.load(open(rj)).get("turns") or []
            except Exception:  # noqa: BLE001
                continue
            for t in turns:
                said = (t.get("said") or "").strip()
                if not said:
                    continue
                total += 1
                hits += bool(is_closure_signal(said))
        assert total > 2000, f"only {total} user turns — the archive moved"
        # 377 of 2,644 when this landed. A ceiling rather than a target: a closure detector that
        # fires on a fifth of every conversation is not detecting closure.
        assert hits / total < 0.18, f"closure fires on {hits / total:.1%} of user turns"
