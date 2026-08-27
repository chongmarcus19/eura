"""The Codex review's two new defects, both reproduced before being fixed.

SELF-REFERENCE. `rejects_taste` T3 produced "What did she suggest?" on THREE of three runs of
that pack, on the same turn, against the same user line — about a recommendation Eura had made
two turns earlier. There is no "she". A conversation-grounding error rather than a fashion one:
the model lost track that IT is the party being rejected.

The reproducibility is the part worth keeping. CD's review reported it as one observation; it
is deterministic on that input, which is what justifies a detector rather than a prompt line.

POLYSEMY. `rejects_taste` T2: "Personality suits you way better than minimal anyway" carded a
literal SUIT to a man who had just said he does not want to look like an accountant. `suits`
reaches the vocabulary through the plural rule, and the walk took "personality" as its modifier.

Third time this round the closed-class rule has applied: the words that are BOTH a garment and
a verb are enumerable (about fifteen), where the modifiers around them are not.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import detect_self_reference_confusion
from services.mart.reference_card import extract_garments

REJECTION = "still not feeling it. i'm not trying to dress like an accountant on the weekend"


class TestSheOwnsHerOwnSuggestion:
    @pytest.mark.parametrize(
        "reply",
        [
            # Verbatim from the three runs.
            "What did she suggest?",
            "What did she actually suggest? Walk me through it and we'll fix it.",
            "What did she actually suggest? That'll tell me where to take it.",
            # The same invention in the other frames it can take.
            "She suggested the minimal thing.",
            "He recommended the blazer?",
            "Your last stylist put you in that?",
            "Whoever suggested that was wrong.",
        ],
    )
    def test_an_invented_source_of_advice_fires(self, reply):
        assert detect_self_reference_confusion(reply, REJECTION)

    @pytest.mark.parametrize(
        "said",
        [
            "my girlfriend said i should try minimal",
            "the shop assistant recommended it",
            "a friend told me to go quieter",
        ],
    )
    def test_a_person_he_established_is_a_real_question(self, said):
        """The under-fire is deliberate. Once he has put a person in the conversation, "what
        did she suggest" is a real question about a real person, and this detector exists to
        catch her INVENTING a source rather than to police pronouns she was handed."""
        assert detect_self_reference_confusion("What did she suggest?", said) == []

    @pytest.mark.parametrize(
        "reply",
        [
            "Fair enough — what actually sounds like you?",
            "Chore jacket over the flannel, carpenter pants, work boots.",
            "What did I suggest that missed?",
            "They work better with the boots.",
        ],
    )
    def test_ordinary_coaching_is_untouched(self, reply):
        """`they` on a styling sentence is the ordinary case — clothes pronominalise exactly
        like people, which is the cry-wolf failure `invented_third_party` is bereavement-gated
        to avoid. This detector reads the attributed-advice frame instead, which is why it can
        run on every turn."""
        assert detect_self_reference_confusion(reply, REJECTION) == []

    def test_it_is_not_covered_by_the_bereavement_detector(self):
        """Checked before building, and the reason this is a sibling rather than a widening:
        `invented_third_party` matches `she` here only with `sensitive=True`, which is gated
        on a bereavement occasion. `rejects_taste` is not one."""
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party("What did she suggest?", REJECTION) == []
        assert detect_invented_third_party("What did she suggest?", REJECTION, sensitive=True)

    def test_it_never_raises(self):
        for junk in (None, "", 123, [], {}):
            assert detect_self_reference_confusion(junk) == []


class TestAGarmentNounUsedAsAVerb:
    @pytest.mark.parametrize(
        "reply,forbidden",
        [
            ("Personality suits you way better than minimal anyway.", "suit"),
            ("Boot up your laptop.", "boot"),
            ("Dress the issue directly.", "dress"),
            ("Tie it together.", "tie"),
            ("Pump the brakes on that.", "pump"),
        ],
    )
    def test_the_verb_use_does_not_card(self, reply, forbidden):
        assert forbidden not in str(extract_garments(reply))

    @pytest.mark.parametrize(
        "reply,expected",
        [
            # THE FALSE-POSITIVE HALF, and it is the half that matters: these words are real
            # garments far more often than they are verbs.
            ("A navy suit works here.", ["navy suit"]),
            ("Lace up boots and a chore coat.", ["boots", "chore coat"]),
            ("Wear the cap backwards.", ["cap"]),
            ("The boots are the natural choice.", ["boots"]),
            ("A camp collar shirt would work here.", ["camp collar shirt"]),
            (
                "Dark jeans or chinos on the bottom, a fitted tee up top, and a light jacket.",
                ["dark jeans", "chinos", "fitted tee", "light jacket"],
            ),
        ],
    )
    def test_the_garment_use_still_cards(self, reply, expected):
        assert extract_garments(reply) == expected

    def test_a_determiner_in_front_settles_it(self):
        """Both signals are required, and this is the pair that shows why: the SAME word, one
        reading each. A garment almost always arrives behind an article, a possessive or a
        colour; a verb almost never does.

        `belt` rather than `top`, which was the obvious choice and the wrong one — `top` is on
        `_TOO_GENERIC` and never carded either way, so it would have tested nothing."""
        assert extract_garments("Belt it at the waist.") == []
        assert extract_garments("A brown leather belt.") == ["brown leather belt"]
