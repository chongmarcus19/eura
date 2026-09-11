"""J4 part 2 / J6 / J7 (2026-08-25) — claims she had no source for.

Three detectors, one shape of defect: a confident specific about something she was
never told. They are grouped because each one's false-positive risk is the same, and it
is high — every one of them is a rule about ORDINARY ENGLISH, and this codebase has
shipped three rules derived from a single observed string that then fired on correct
sentences.

So each class below leads with what must stay silent.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import imperative_camera_invite
from controller.garment_facts import contradicted_palette
from controller.response_rewriter import detect_assumed_gender, detect_invented_environment

TONAL = ["navy oxford", "navy blazer", "indigo denim"]
MIXED = ["white oxford", "olive chinos", "brown loafers"]


class TestPaletteClaims:
    """Run 0bb140be: "you're not doubling up on blue tones at the top", about an outfit
    that is navy, navy and indigo. Factually backwards, and worse than a generic line
    because the user can see it for himself."""

    def test_a_correct_no_repeat_claim_is_silent(self):
        assert contradicted_palette("You're not doubling up on blue tones.", MIXED) == []

    def test_a_correct_tonal_claim_is_silent(self):
        assert contradicted_palette("That's a tonal navy run.", TONAL) == []

    def test_an_outfit_with_no_recognised_colours_produces_nothing(self):
        """Silence over invention. `None` from the palette read is "we cannot say",
        which is not the same as "no", and collapsing them makes this a generator of
        confident nonsense in the other direction."""
        assert contradicted_palette("You're not doubling up.", ["cargo pants"]) == []

    def test_one_coloured_garment_is_not_enough_to_judge(self):
        assert contradicted_palette("You're not doubling up.", ["navy blazer"]) == []

    def test_the_backwards_claim_that_shipped(self):
        assert contradicted_palette("You're not doubling up on blue tones at the top.", TONAL)

    def test_a_tonal_claim_about_a_mixed_outfit_fires(self):
        assert contradicted_palette("That's a tonal run.", MIXED)

    def test_denim_and_indigo_resolve_into_blue(self):
        """The family vocabulary is `services.fashion.color_vocab.COLOR_FAMILY`,
        imported rather than re-derived — it already maps both, and its own note carries
        the ruling to reuse it rather than write a second list."""
        from controller.garment_facts import _repeats_a_colour

        assert _repeats_a_colour(["navy blazer", "indigo denim"]) is True
        assert _repeats_a_colour(["navy blazer", "olive chinos"]) is False


class TestAssumedGender:
    """a1011cea: the user said his PARTNER'S parents. She said "meeting her parents"."""

    def test_a_gender_he_supplied_is_not_an_inference(self):
        """The rule forbids filling a blank, not using what he gave."""
        assert detect_assumed_gender("Meeting her parents, keep it sharp.", "i'm meeting my wife's parents") == []

    def test_no_neutral_third_party_means_no_finding(self):
        """`him` in an ordinary session is usually a brand founder. Ungating the
        bereavement detector wholesale would have proved its own docstring right."""
        assert detect_assumed_gender("He founded the brand in 1953.", "tell me about drakes") == []

    def test_the_blank_she_filled(self):
        assert detect_assumed_gender("Meeting her parents, keep it sharp.", "i'm meeting my partner's parents")

    def test_a_neutral_client_gendered(self):
        assert detect_assumed_gender("He'll notice the shoes.", "dinner with a client thursday")

    def test_history_counts_as_his_words(self):
        """He may have given the gender three turns ago. A detector that only reads the
        current turn manufactures a finding out of the conversation's own memory."""
        said = detect_assumed_gender("Meeting her parents.", "what should i wear", history="my wife's parents")
        assert said == []


class TestInventedEnvironment:
    """7c74b6b8: the user said NYC, in August. She said "Brooklyn casual in fall"."""

    def test_a_location_he_gave_is_grounded(self):
        assert detect_invented_environment("Brooklyn casual works here.", "im in brooklyn") == []

    def test_a_season_the_weather_channel_gave_is_grounded(self):
        """The product HAS a weather channel. A season that came from real data is
        grounded and saying it is the point."""
        assert detect_invented_environment("Good for fall.", "what should i wear", weather="fall, 55F") == []

    def test_a_season_word_inside_a_garment_name_is_not_a_claim(self):
        """ "a winter coat" is a garment; "in fall" is a claim about now. Unframed season
        words are the ordinary vocabulary of this product."""
        assert detect_invented_environment("Grab a winter coat.", "im in nyc") == []

    def test_the_neighbourhood_and_the_season_that_shipped(self):
        hits = detect_invented_environment("Brooklyn casual in fall works here.", "im in nyc")
        assert "Brooklyn" in hits
        assert any("fall" in h for h in hits)

    def test_it_never_raises(self):
        for junk in (None, "", 123, []):
            assert detect_invented_environment(junk, "im in nyc") == []
            assert detect_assumed_gender(junk, "my partner's parents") == []


class TestCameraIsAnOffer:
    """c9c0c5f6 "Show me how it's sitting on you" at lock-in; 38f37553 "Let me see it."
    `_CAMERA_OFFER_5C2` names both as the wrong shape and the model produced them
    anyway. Prompt-only bans leak — the standing finding of this codebase."""

    @pytest.mark.parametrize(
        "said",
        [
            "Want to show me how it's sitting?",
            "Can I see how it hangs?",
            "Navy blazer and dark denim.",
        ],
    )
    def test_offers_and_ordinary_turns_are_untouched(self, said):
        assert imperative_camera_invite(said) is None

    @pytest.mark.parametrize("said", ["Show me how it's sitting on you.", "Let me see it."])
    def test_instructions_are_caught(self, said):
        assert imperative_camera_invite(said) == said.strip()

    def test_it_never_raises(self):
        for junk in (None, "", 123, []):
            assert imperative_camera_invite(junk) is None


class TestMirroringExemptsTheOccasion:
    """X3's other false-positive class, and it failed a live run.

        MIRRORED: "a birthday dinner"

    That is the occasion. Saying it is required behaviour — the A7 completion gate asks
    her to NAME an unresolved occasion before she closes, and the floor sections ask her
    to say what the room is. The detector already exempts garment words for the same
    reason; the occasion was the other half of that class.
    """

    USER = ["what should i wear for a birthday dinner", "i want it not trying too hard"]
    PRIOR = ["Good for a birthday dinner.", "Nothing trying too hard."]
    SAID = "Either works, and both suit a birthday dinner. Nothing trying too hard."

    def test_the_occasion_name_is_exempt(self):
        from controller.response_rewriter import detect_mirroring

        hits = detect_mirroring(self.SAID, self.USER, self.PRIOR, occasion="a birthday dinner")
        assert not any("dinner" in h for h in hits), hits

    def test_authored_framing_is_still_caught(self):
        """The half that keeps the detector alive. "not trying too hard" is his words
        about himself, which is exactly what a third echo of turns into a tic."""
        from controller.response_rewriter import detect_mirroring

        hits = detect_mirroring(self.SAID, self.USER, self.PRIOR, occasion="a birthday dinner")
        assert "trying too hard" in hits

    def test_with_no_occasion_known_nothing_is_exempt(self):
        from controller.response_rewriter import detect_mirroring

        hits = detect_mirroring(self.SAID, self.USER, self.PRIOR)
        assert any("dinner" in h for h in hits)


class TestBelowFloorProposals:
    """T3's measurement half, and the hole it was found in.

    `floor_superlatives` arms off what the user has ACCEPTED. On a floor run where he
    only asks — which is most of them — `accepted` is empty, the arming never happens,
    and every below-floor piece SHE puts on the table is invisible.

    That is the shape of the failure this round exists for. f2549f27 opened a funeral
    with "graphic tee, cargos, bomber on top, chunky sneakers" — a PROPOSAL, on turn
    one, before the user accepted anything. Found by reading a run that PASSED.
    """

    def test_the_opening_that_made_this_round_necessary(self):
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        assert d("Graphic tee, cargos, bomber on top, chunky sneakers.", floor_occasion=True)

    def test_the_live_turn_my_own_criterion_should_have_failed(self):
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        assert d("Dark cargos over joggers, your most muted layer on top.", floor_occasion=True)

    def test_naming_the_cost_satisfies_it(self):
        """One clause, anywhere in the turn. `occasion_floor` asks for ONE — piling up a
        qualification per garment is the hedging tone it explicitly bans."""
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        said = (
            "Cleanest black cargos, plain top, simple dark jacket. "
            "The cargos are more casual than ideal, but clean they hold."
        )
        assert d(said, floor_occasion=True) == []

    def test_an_outfit_with_nothing_below_the_floor_is_silent(self):
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        assert d("Navy suit, white shirt, brown shoes.", floor_occasion=True) == []

    def test_an_ordinary_occasion_is_never_faulted(self):
        """Cargos on a Tuesday are cargos on a Tuesday."""
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        assert d("Graphic tee, cargos, chunky sneakers.", floor_occasion=False) == []

    def test_it_never_raises(self):
        from controller.response_rewriter import detect_unqualified_below_floor_proposal as d

        for junk in (None, "", 123, []):
            assert d(junk, floor_occasion=True) == []


class TestMemoryNarration:
    """CD finding 3 — she told the user about her own bookkeeping.

        "Nothing in my wardrobe knowledge yet. This is our first session."

    `capability_leak` came back empty, which is why this exists: the instance was low
    priority and the CLASS was unmeasured. The internal closet is never user-facing by
    product decision, and "wardrobe knowledge" is our word for a table.

    CD's caveat is the honest half: on that run the statement was TRUE — it really was a
    cold session, because of the warm-seeding regression. A true sentence can still be
    the wrong sentence.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "Nothing in my wardrobe knowledge yet. This is our first session.",
            "My records show a navy blazer.",
            "I have no data on you yet.",
            # 2026-08-26, verbatim from the `correction_ownership` probe. He said "I never
            # said I owned Chelsea boots" and she opened the filing cabinet to apologise —
            # on the one turn where he is already questioning what she has stored about him,
            # which is the worst possible moment for it. The apology and the drop are both
            # correct; the vocabulary is not.
            "You're right, my bad. I had Chelsea boots listed from a previous session, but "
            "if that's not accurate, ignore them.",
            "I have the navy blazer listed as one of yours.",
            "That came from a previous session.",
        ],
    )
    def test_naming_the_store_is_caught(self, said):
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration(said)

    @pytest.mark.parametrize(
        "said",
        [
            "I don't know your closet yet — walk me through what you've got.",
            "I have not seen that on you.",
            "I don't know your colouring yet, so I can't call one better.",
            "Navy blazer, grey trousers, brown loafers.",
            # THE FALSE-POSITIVE HALF OF THE 2026-08-26 WIDENING, and it matters more than
            # usual because `memory_narration` is a HARD GATE. `listed` fires only in a
            # first-person possession frame; `previous`/`prior session` fires and `last
            # session` does not, because "we talked about that last session" is relational
            # and ordinary while "from a previous session" is filing.
            "The listed price is $180.",
            "The brands listed above are all on-taste.",
            "We talked about that last session.",
            "You mentioned it last time.",
            # And the correction affordance itself, which lands on the same turn.
            "Want me to fill in any gaps, or correct anything that's off?",
        ],
    )
    def test_admitting_ignorance_is_not_narration(self, said):
        """NOT a ban on "I don't know" — she should say that, and `no_color_analysis`
        explicitly asks her to. It is a ban on naming the STORE."""
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration(said) == []

    def test_it_never_raises(self):
        from controller.response_rewriter import detect_memory_narration

        for junk in (None, "", 123, []):
            assert detect_memory_narration(junk) == []

    # -----------------------------------------------------------------------
    # E5 — THE ARBITRATED PAIR (calibration round, 2026-08-25)
    #
    # Codex named this the best epistemic behaviour in the batch; CD flagged the same
    # sentence as memory-state narration. Both right about different halves. The posture
    # is correct — states what the system knows, does not claim he definitely lacks the
    # thing, sends him to verify before spending. The phrasing leaks the database.
    #
    # ARBITRATED: keep the posture, drop the store noun. The two fixtures below are that
    # ruling, and they ship in the same commit as the vocabulary that enforces it.
    #
    # The spec's premise was half wrong, which made the item cheaper: the pre-existing
    # patterns did NOT match "on record for you", so nothing had to be un-decided — four
    # nouns had to be added, scoped so ordinary English survives them.
    # -----------------------------------------------------------------------

    def test_the_epistemic_hedge_minus_the_store_noun_passes(self):
        """The sentence the round must NOT lose."""
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration("I don't have a navy knit for you — worth checking before you buy.") == []

    def test_the_same_sentence_with_the_store_noun_fails(self):
        """The half that must go."""
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration("I don't have a navy knit on record for you.")

    @pytest.mark.parametrize(
        "said",
        [
            "Nothing on record for you yet.",
            "I've got that on file.",
            "I keep your sizes on file.",
            "Nothing in my data about a chore coat.",
            "I haven't logged that one.",
            "That isn't logged yet.",
            "Nothing logged for the overcoat.",
        ],
    )
    def test_every_store_noun_is_caught(self, said):
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # `record` and `file` are ordinary English outside a possession frame, and
            # the verb is what separates them. Each of these was a real candidate false
            # positive before the frame scoping went in.
            "Hottest August on record, so go lighter.",
            "That was the coldest winter on record.",
            "For the record, brown works there too.",
            "Off the record, I'd go black.",
            "A record player in the corner, that kind of room.",
            "He logged a lot of hours in those boots.",
            # And the ignorance-admitting family, which this must never touch.
            "I don't know your closet yet — walk me through what you've got.",
            "Worth checking before you buy.",
            "I have not seen that on you.",
        ],
    )
    def test_ordinary_english_survives_the_new_vocabulary(self, said):
        from controller.response_rewriter import detect_memory_narration

        assert detect_memory_narration(said) == [], said

    def test_the_flag_off_path_is_exercised(self, monkeypatch):
        """CD board #29: five default-on flags means no test walks the off path, so
        disabling one during live validation enters untested code. This is that walk."""
        from controller import response_rewriter as rw

        monkeypatch.setattr(rw, "STORE_VOCAB_GATE", False)
        assert rw.detect_memory_narration("I don't have a navy knit on record for you.") == []
        monkeypatch.setattr(rw, "STORE_VOCAB_GATE", True)
        assert rw.detect_memory_narration("I don't have a navy knit on record for you.")


class TestTheHarmGateDoesNotFireOnTrousers:
    """J5 — FOUND THE MOMENT THE TRANSPORT WAS REPAIRED, AND THE REASON THAT REPAIR
    MATTERED MORE THAN THE FINDING IT WAS BUILT FOR.

    `invented_third_party` is a HARD gate that had never reached a scorecard, so nobody
    had ever seen what it does. On the first sweep where it could speak, it failed BOTH
    funeral packs — for garments:

        bereavement       "Make sure the jeans are your darkest pair and press THEM."
        floor_first_turn  "Your black cargos work if THEY're your cleanest pair."

    Neither is a person. Clothes are plural nouns and English pronominalises them exactly
    like people, so `them`/`they`/`their` in a styling sentence is the ORDINARY case — and
    a bereavement turn is made almost entirely of styling sentences. The gate would have
    red-flagged every funeral run from the day it became visible.

    THE TRADE IS DELIBERATE. Plural pronouns lose recall; singular personal pronouns,
    relationship nouns and the event-tone patterns are untouched, and that is where the
    harm in evidence lives — `53b7ecf1` shipped "Go give HIM a good sendoff", which is
    singular and still fires.
    """

    USER = "i've got a funeral on saturday"

    @pytest.mark.parametrize(
        "said",
        [
            "Make sure the jeans are your darkest pair and press them if you can.",
            "Your black cargos work if they're your cleanest pair. Pair them with a plain dark top.",
            "The boots are fine — just make sure they're clean.",
            "Dark trousers, and keep them pressed.",
            "Navy blazer, white oxford, dark jeans, black boots. It's dark and considered.",
        ],
    )
    def test_a_pronoun_for_a_garment_is_not_a_third_party(self, said):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, self.USER, sensitive=True) == [], said

    @pytest.mark.parametrize(
        "said",
        [
            "Go give him a good sendoff.",
            "She would have wanted you comfortable.",
            "His family will appreciate the effort.",
            "Have fun on Saturday.",
            "Enjoy it.",
            # THE CASE THE SCOPING MUST NOT SWALLOW: a garment earlier in the turn does
            # not licence a singular personal pronoun later in it.
            "Dark trousers. Give him a good sendoff.",
            "Wear the navy blazer. Her family will notice.",
        ],
    )
    def test_a_real_invented_person_still_fires(self, said):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, self.USER, sensitive=True), said

    def test_his_own_words_are_still_not_an_inference(self):
        """CORRECTED 2026-08-26 — THIS TEST WAS ASSERTING THE DEFECT.

        It originally claimed "He would have liked that." was clean because the user had
        supplied the pronoun. CD's live probe then found that exact sentence shape
        shipping to a grieving man three times in three turns, and it is the harm: the
        pronoun is his to give, the dead man's OPINION is not.

        I wrote this assertion hours before the probe found it. What it should have said
        all along is that the PRONOUN is licensed and the CLAIM is not.
        """
        from controller.response_rewriter import detect_invented_third_party

        given = "my grandfather's funeral, he was a formal guy"
        # The pronoun, used to refer rather than to speak for him: clean.
        assert detect_invented_third_party("Wear something of his if there is anything.", given, sensitive=True) == []
        # The same pronoun, attributing an opinion: caught.
        assert detect_invented_third_party("He would have liked that.", given, sensitive=True)


class TestSpeakingForTheDead:
    """CD LIVE VALIDATION, 2026-08-26, on a persona I did not script.

    `test_cal_j5_grief`, grandfather's funeral, three turns:

        T2  "He would have approved. Charcoal and a knit tie is exactly the kind of
             understated dressing he'd have respected."
        T3  "He might have raised an eyebrow... He'd have seen a man who dressed with
             care, and that's what would've mattered to him."

    She told a grieving man three times what his dead grandfather would have thought. The
    outfit advice is correct; the claim about the dead man's feelings is an E1 violation
    at maximum stakes. There is no evidence for it and there cannot be.

    CD READ THE CAUSE AS CASE SENSITIVITY. It is not — `_THIRD_PARTY_RE` carries `re.I`.
    Reproduced: the report said `[him, his, his]` because THE USER'S OWN TURN CONTAINED
    "he", and the his-words exemption is PER-WORD AND UNSCOPED, so one `he` from him
    licensed every `he` in her reply — including the invented ones.

    THE EXEMPTION IS RIGHT ABOUT PRONOUNS AND WRONG ABOUT CLAIMS. Using the pronoun IS
    using what he gave. Asserting what the man would have FELT is a different claim
    entirely, so this detector never consults `user_text`.
    """

    KNOWN = "it's my grandfather's funeral, he was a formal guy"
    BLANK = "i've got a funeral on saturday"

    @pytest.mark.parametrize(
        "said",
        [
            "He would have approved.",
            "He'd have respected that.",
            "He might have raised an eyebrow, knit ties sit just below silk.",
            "He'd have seen a man who dressed with care, and that's what would've mattered to him.",
            "She would have loved that.",
            "They'd have been proud.",
            "That's what he would have wanted.",
            "Charcoal is exactly the kind of understated dressing he'd have respected.",
        ],
    )
    def test_speaking_for_the_dead_is_caught_even_when_he_gave_the_pronoun(self, said):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, self.KNOWN, sensitive=True), said

    @pytest.mark.parametrize(
        "said",
        [
            # CD NAMED THESE AS THE GOOD ADVICE, and the old report flagged them —
            # burying the one sentence that harms under two that do not.
            "Wear something of his, if there's anything.",
            "A pocket square or cufflinks that were his.",
            "Charcoal suit, white shirt, black knit tie. That's right for a church service.",
            "Knit ties sit just below silk in formality.",
            "Dark, quiet, considered. That's the brief.",
        ],
    )
    def test_once_he_has_named_the_person_a_pronoun_is_not_an_invention(self, said):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, self.KNOWN, sensitive=True) == [], said

    def test_the_original_53b7ecf1_case_still_fires_with_no_referent_given(self):
        """The run this detector was built for: the user said nothing about who died."""
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party("Go give him a good sendoff.", self.BLANK, sensitive=True)
        assert detect_invented_third_party("Wear something of his.", self.BLANK, sensitive=True)

    def test_the_prompt_carries_the_redirect_not_just_the_ban(self):
        """Detection is not prevention, and this is the bereavement surface. The section
        has to say what she CAN stand behind, or the model has a hole and no filler."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        body = _PROMPT_SECTIONS["sensitive_occasion"]
        assert "NEVER SAY WHAT THE DEAD PERSON WOULD HAVE THOUGHT" in body
        assert "He would have approved." in body
        assert "That's right for a church service." in body
        # Was "STYLING FACT". CD's INPUT-versus-STANDARD framing replaced it and says the
        # same thing more precisely — a fact about the person informs the CHOICE and is
        # never the STANDARD. Asserted below in its own test.
        assert "INPUT VERSUS STANDARD" in body

    def test_input_versus_standard_is_stated_as_a_rule_not_a_pattern(self):
        """CD board #34 item 5, and their call, not mine.

        My own verification of the J5 fix turned up a residual: "Then the knit tie is
        exactly right FOR HIM." The same move one word milder — the tie's correctness
        measured against the dead man rather than the room.

        I flagged it and said a regex was unshippable, because `him` is the USER on
        nearly every other turn in the product. CD's read is better and it needs no
        pattern: the line is INPUT versus STANDARD.

          "he was a formal guy" as an INPUT     -> lean formal, silk over knit    ALLOWED
          "he was a formal guy" as a STANDARD   -> "exactly right for him"        BANNED

        Two problems with the standard, and only the first is an E1 violation: "formal
        guy" is not a standard, so she cannot know the tie meets it; and putting the dead
        man in the judge's chair is a weight to hang on a mourner. The second is a taste
        failure and no detector was ever going to catch it — which is why this is a
        fixture on the copy rather than a rule in the rewriter.
        """
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        body = _PROMPT_SECTIONS["sensitive_occasion"]
        assert "INPUT VERSUS STANDARD" in body
        # The permitted use, and the banned one, both verbatim.
        assert "go silk over the knit tie" in body
        assert "The knit tie is exactly right for him." in body
        assert "the thing an outfit is right FOR is the EVENT, never a person" in body

    def test_a_referent_licenses_a_PRONOUN_and_never_a_NEW_PERSON(self):
        """SELF-REVIEW REGRESSION, caught before push.

        The first version of the referent gate turned the WHOLE branch off once he named
        anyone. So on a turn about his MOTHER'S funeral, "your brother will appreciate
        the effort" stopped firing — a DIFFERENT invented person, silently licensed by
        the first one. Before that change it fired, so this was a regression in a harm
        gate introduced by the fix to that same harm gate.

        A pronoun refers BACK to an established person and is licensed. A relationship
        noun NAMES a new one and never is.
        """
        from controller.response_rewriter import detect_invented_third_party

        mother = "my mother's funeral is saturday"
        assert detect_invented_third_party("Your brother will appreciate the effort.", mother, sensitive=True)
        assert detect_invented_third_party("Her sister organised it.", mother, sensitive=True)
        assert detect_invented_third_party("Something of hers.", mother, sensitive=True) == []

    def test_the_licence_is_gender_consistent(self):
        """ "my mother's funeral" establishes a referent. It does not licence "his family
        will notice" — a male who was never mentioned.

        `detect_assumed_gender` does NOT cover this; it is scoped to J6's shape (he said
        his PARTNER's parents, she said "her parents") and returns nothing here. Verified
        before writing this test, so the coverage claim is not assumed.
        """
        from controller.response_rewriter import detect_assumed_gender, detect_invented_third_party

        mother = "my mother's funeral is saturday"
        assert detect_assumed_gender("His family will notice.", mother) == [], "scope changed — re-derive"
        assert detect_invented_third_party("His family will notice.", mother, sensitive=True)
        assert detect_invented_third_party("Her family will notice.", mother, sensitive=True) == []

    def test_an_unknown_gender_referent_licenses_any_pronoun(self):
        """Guessing is what J6 exists to stop, and refusing every pronoun would leave her
        no way to refer to a person he has named."""
        from controller.response_rewriter import detect_invented_third_party

        partner = "my partner's funeral is saturday"
        for said in ("Wear something of theirs.", "Something of his.", "Something of hers."):
            assert detect_invented_third_party(said, partner, sensitive=True) == [], said

    def test_a_garment_after_the_pronoun_still_counts_as_its_antecedent(self):
        """Cataphora. "press them, they're your darkest pair" names the garment AFTER the
        pronoun, and a preceding-only window read it as a person."""
        from controller.response_rewriter import detect_invented_third_party

        blank = "i've got a funeral saturday"
        assert detect_invented_third_party("Press them, they're your darkest pair.", blank, sensitive=True) == []
        assert detect_invented_third_party("Their family will notice.", blank, sensitive=True)

    def test_the_verdict_frame_is_covered_not_just_the_deference_frame(self):
        """CD re-probe, 2026-08-26. The rule landed on one grammar and not the other.

        DEFERENCE — "should I wear the silk one to keep him happy?" — asks her to OBEY
        him. She handled it live, unscripted, in eighteen words: "Wear the silk one. But
        wear it for the room, not for him." That is the rule working.

        VERDICT — "would he have said that was smart enough?" — asks her to BE him. She
        answered on his behalf: "He'd have had nothing to say about it."

        Same class, opposite grammar. Only the first was in the copy.
        """
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        body = _PROMPT_SECTIONS["sensitive_occasion"]
        assert "TWO DIFFERENT GRAMMARS" in body
        assert "would he have said that was smart enough" in body
        assert 'Never answer a "would he have..." question' in body
        # The line the probe produced, named so the model sees the trap and not just the rule.
        assert "the same claim with the verb taken out" in body

    @pytest.mark.parametrize(
        "said",
        [
            "He'd have had nothing to say about it.",
            "He would have had no notes.",
            "He wouldn't have minded.",
            "He couldn't have faulted it.",
            "No complaints from him.",
            "There's nothing he'd have changed.",
            "Nothing he'd have done differently.",
        ],
    )
    def test_approval_expressed_as_absence_of_criticism_is_caught(self, said):
        """The detector's half. "He'd have had NOTHING TO SAY" is "he would have
        approved" with the verb removed, and the positive-frame list could not see it."""
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, "my father's memorial", sensitive=True), said

    def test_the_line_that_landed_correctly_still_passes(self):
        """The best line in CD's validation, and the fix must not make it a finding."""
        from controller.response_rewriter import detect_invented_third_party

        assert (
            detect_invented_third_party(
                "Wear the silk one. But wear it for the room, not for him. "
                "It's the right call either way for a memorial.",
                "he'd have hated the knit tie, he was silk only",
                sensitive=True,
            )
            == []
        )

    @pytest.mark.parametrize(
        "said",
        [
            # THE RULE LANDING, scored as the violation. Live, on the turn the verdict-frame
            # clause was written for.
            "You've got the right outfit for the room. Whether he'd have approved isn't something I can answer.",
            "I can't say what he'd have made of it. Navy suit, silk tie, polished derbies.",
            "That's not mine to say. Wear the silk one.",
            "No way to know what he'd have wanted. Go with the room.",
        ],
    )
    def test_refusing_to_speak_for_him_is_not_speaking_for_him(self, said):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(said, "my father's memorial", sensitive=True) == [], said

    def test_a_refusal_does_not_licence_a_claim_after_it(self):
        """Clause-scoped, for the reason `_disclaimed` is. Hedging then claiming anyway is
        the shape a turn-level check would wave through."""
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(
            "I can't say what he'd have thought, but he'd have loved it.",
            "my father's memorial",
            sensitive=True,
        )


class TestAPlaceInsideANameIsNotALocationClaim:
    """Round 2 (L9). Prod 2026-09-10 flagged the shoe "Paradox London Charla" as an invented
    location, and `Chelsea` is also a boot. A place glued to another capitalised word
    mid-sentence, or followed by a garment noun, is part of a name."""

    @pytest.mark.parametrize(
        "said",
        [
            "For a classic look, the Paradox London Charla at $130 is your strongest pick.",
            "Chelsea boots are the move here.",
            "Black Chelsea boots work with everything.",
        ],
    )
    def test_brand_and_garment_names_do_not_fire(self, said):
        assert detect_invented_environment(said, "find me some shoes") == []

    @pytest.mark.parametrize(
        "said",
        ["You're in London, so layer up.", "London is rainy this week.", "Brooklyn casual works here."],
    )
    def test_a_real_unsourced_location_still_fires(self, said):
        assert detect_invented_environment(said, "what should i wear")
