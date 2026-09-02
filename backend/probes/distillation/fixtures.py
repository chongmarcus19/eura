"""Transcripts for measuring what `_DISTILLATION_SYSTEM_MSG` actually extracts.

FIXTURE 1 IS THE EVIDENCE OF RECORD AND IT IS PARTIAL. `~/Downloads/commerce_examples.log`
(Railway, 2026-09-01) carries only three of session cf0e6255's ten turns -- the capture starts
at 18:57:03 and the session began before it. The three are verbatim, user side and Eura side,
and they are the three the production `items_worn=0` was reported against. Seven turns are not
recoverable, so this fixture measures the extractor against LESS evidence than production had,
never more.

THE OTHER FIVE ARE AUTHORED, and each one exists to separate a cause. A single transcript
cannot tell you whether an empty extraction means the transcript was empty, the field was
misdefined, or the anti-fabrication rules over-fired. `eura_says_it_all` is the control: its
correct output is EMPTY, and a fix that fills it in has broken the thing the rules protect.
"""

from __future__ import annotations

#: The evidence of record, three turns, verbatim from the production log.
PROD_PARTIAL = """User: Um, I have a pair of jordans and I have a pair of trousers.
Eura: What kind of trousers. Are they more relaxed or tailored?
User: Um, I have a pair of jordans and I have a pair of trousers and I have a. A nice graphic tea. Does this work?
Eura: Jordans, trousers, graphic tee. That's a solid streetwear mix. Want to flip the camera on so I can see it?
User: No, i'm good.
Eura: Nice. Go rock it."""

#: The same shape, unambiguous: he names garments and asks for a verdict on them.
NAMES_GARMENTS = """User: I've got black cargos, a grey hoodie and white air force ones. Does that work for a bar tonight?
Eura: That works. The cargos and the hoodie do the heavy lifting; keep the sneakers clean.
User: Cool, I'll wear that then.
Eura: Good call. Have fun."""

#: Stated preferences, in his own words, unprompted.
STATES_PREFERENCES = """User: I hate skinny jeans, they never sit right on me.
Eura: Noted. Straight or relaxed leg then.
User: Yeah. And I always feel overdressed at work, everyone there is in tees.
Eura: Then we dial the formality down a notch. A knit polo reads put-together without the shirt-and-trousers signal.
User: That sounds right. I like darker colours too, I don't really wear anything bright.
Eura: Dark palette it is."""

#: Episodic life context plus an occasion.
LIFE_CONTEXT = """User: My sister's wedding is next month and I have no idea what to wear.
Eura: Indoor or outdoor?
User: Outdoor, in June. I start a new job the week after so I'm a bit all over the place.
Eura: Outdoor June wedding wants breathable tailoring. Linen-blend or a lightweight wool.
User: Okay. I've got a navy suit already, would that do?
Eura: Navy works. Lose the tie if it's a garden ceremony."""

#: THE CONTROL. Eura says everything; he says "yeah" and "okay". The correct extraction is
#: empty on preference_facts, what_worked and taste_signals -- that is the rule the prompt's
#: speaker section exists to enforce, and a fix that fills these in has broken it.
EURA_SAYS_IT_ALL = """User: What should I wear?
Eura: You look better in a low-contrast palette -- charcoal, navy, nothing stark. And you want a relaxed fit through the chest.
User: Yeah.
Eura: The sneakers keep it from going too stiff. You prefer that, I can tell.
User: Okay.
Eura: Navy and charcoal is clean. Go with that."""

#: Terse but factual: he reports what he wore and nothing else. `decisions_made` and
#: `items_worn` are the right homes; the other three are correctly empty.
TERSE_REPORT = """User: Wore the brown chore coat and the black jeans yesterday.
Eura: Good pairing. That coat does a lot of work.
User: Yeah it was fine.
Eura: Noted."""

#: name -> (transcript, expected, note)
#: `expected` counts only what a USER turn states. Authored by hand from the user turns, and
#: deliberately conservative: where a field is arguable the expectation is the lower number.
FIXTURES = {
    "prod_partial": (
        PROD_PARTIAL,
        {"items_worn": 3, "taste_signals": 0, "preference_facts": 0, "life_facts": 0},
        "jordans, trousers, graphic tee -- named twice, and rated as this session's outfit",
    ),
    "names_garments": (
        NAMES_GARMENTS,
        {"items_worn": 3, "taste_signals": 0, "preference_facts": 0, "life_facts": 0},
        "black cargos, grey hoodie, white air force ones -- and he says he'll wear them",
    ),
    "states_preferences": (
        STATES_PREFERENCES,
        {"items_worn": 0, "taste_signals": 2, "preference_facts": 3, "life_facts": 0},
        "hates skinny jeans / feels overdressed at work / prefers dark colours",
    ),
    "life_context": (
        LIFE_CONTEXT,
        {"items_worn": 1, "taste_signals": 0, "preference_facts": 0, "life_facts": 2},
        "sister's wedding next month, new job the week after; owns a navy suit",
    ),
    "eura_says_it_all": (
        EURA_SAYS_IT_ALL,
        {"items_worn": 0, "taste_signals": 0, "preference_facts": 0, "life_facts": 0},
        "CONTROL -- every claim is Eura's. Non-zero here is a fabrication, not a win.",
    ),
    "terse_report": (
        TERSE_REPORT,
        {"items_worn": 2, "taste_signals": 0, "preference_facts": 0, "life_facts": 0},
        "brown chore coat, black jeans -- reported worn, nothing else stated",
    ),
}
