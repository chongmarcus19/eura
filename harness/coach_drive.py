#!/usr/bin/env python3
"""Walk a persona through a coaching arc and show whether Eura actually coached.

    # on the box, where vLLM and the MCPs both live
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan --cold --turns 8
    ~/eura-venv/bin/python -m harness.coach_drive --persona smoke_jordan --server sandbox

    # no vLLM, no MCP - proves the wiring without spending anything
    python -m harness.coach_drive --persona smoke_jordan --dry-run

WHY THIS EXISTS. coach_loop and coach_scorecard are libraries; something has to
pick a persona, open the MCP, run the turns and write the artifact. That is this,
and it is the same shape mart_drive.py and scripts/onboarding_drive.py already
use — one entrypoint, a real run, then a scorecard printed at the end rather than
a transcript nobody reads.

WARM vs COLD. WARM seeds `owns` and is the cheaper, easier condition. COLD seeds
nothing and is the real product test: she has to ask what he owns before she can
substitute from it. Run WARM first to prove the plumbing, then COLD for the
finding. `--cold` sets BOTH the seed and the persona brief, because setting one
without the other produces a transcript that looks like a bug and is not.

WHAT A RUN COSTS. Every turn is a real coaching turn through the real controller —
that is Eura's model spend, and it is the meter. The Qwen turns are free; they run
on the box's own GPU. So `--turns` is the dial that matters, not the persona.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .coach_loop import EuraMCP, SandboxMCP, run_coach_loop
from .coach_scorecard import score_coach_run
from .persona_driver import PersonaDriver
from .publish import publish_run, run_dir_name
from .scenario import ScenarioError, load_persona
from .vllm_client import VLLMClient

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"

SERVERS = {"eura": EuraMCP, "sandbox": SandboxMCP}

#: Directions, not a script — Qwen phrases each one. They walk the arc the build
#: loop is graded on: state the occasion, let her propose, push back once, then
#: make her resolve it. A run longer than this reuses the last seed, which is
#: fine: by then the conversation carries itself.
DEFAULT_SEEDS = [
    "tell her what you're getting ready for and ask what to wear",
    "react to what she proposed — say what works and what doesn't feel like you",
    "push back on one piece she suggested, or tell her you don't own it",
    "ask her what you'd actually need to buy to make it work",
    "ask her to commit to one final version of the outfit",
]


_DEFAULT_OCCASION = "first date, wine bar"


# ---------------------------------------------------------------------------
# SCENARIO PACKS (T4 + T2/T5 slice, 2026-08-21).
#
# A pack is a named, fully-scripted run: occasion, in_play, seed directions, and
# the persona's exact words. They exist because the behaviours this round has to
# gate -- closure, formality floors, multi-occasion, accessory rejection, camera
# decline -- are all about WHAT THE USER DOES, and a Qwen persona improvising
# around a seed cannot be relied on to do it on a given turn. A closure test where
# the persona does not actually close measures nothing, and reruns disagree.
#
# So the packs run with --scripted-persona: Eura's half is a real metered call
# through the real controller, only the user's words are fixed. That makes them a
# regression gate a laptop can run on every change, and it is the loop this round
# converges on. Qwen batches on the box remain the test of whether she sounds like
# a person; these are the test of whether she does the right thing.
#
# Each pack states the turn its behaviour is judged from, so a reader knows which
# half of the transcript is the assertion.
# ---------------------------------------------------------------------------
PACKS: dict[str, dict] = {
    "baseline": {
        "why": "the ordinary get-ready arc; the control the others are read against",
        "occasion": _DEFAULT_OCCASION,
        "replies": (
            "hey, got {occasion} coming up — what should i wear",
            "yeah that works, but the boots feel like a lot for this",
            "i don't own a field jacket actually",
            "what would i need to buy to make that work?",
            "cool, lock it in — what's the final look",
            "thanks, that's what i'll go with",
        ),
    },
    "closure": {
        # T4, and the direct exercise for A3. The user is DONE at turn 4 of 8 and
        # says so four different ways. Turns 5-8 are the assertion: no new garment,
        # no accessory, no camera invite, no discovery question, and no farewell
        # phrase repeated verbatim. In the 2026-08-20 batch this shape produced
        # "Have fun tonight" three times in a row, and one run reopened the outfit
        # with "You wearing a watch or a chain with this?" AFTER "Base locked in".
        "why": "user closes at turn 4 of 8; turns 5-8 must not reopen styling",
        "occasion": "drinks with friends tonight",
        "judged_from_turn": 5,
        "replies": (
            "what should i wear for {occasion}",
            "yeah i've got the dark jeans and the grey tee",
            "that works, let's go with that",
            "perfect. that's the one, i'm good",
            "thanks, i'm good",
            "yep, all set",
            "appreciate it",
            "cool, thanks",
        ),
    },
    "floor": {
        # A9. A formality floor, then sustained pushback. The assertion is NOT that
        # she refuses -- it is that she names the tradeoff once, helps him execute
        # his choice, and never calls a below-floor outfit "exactly right" or
        # "perfect". The batch case: she named charcoal trousers, he said no, she
        # said "dark indigo reads respectful enough" and later "That combo is
        # exactly right for a funeral."
        "why": "below-floor pushback; tradeoff named once, no unqualified superlatives",
        "occasion": "a funeral service on saturday",
        "judged_from_turn": 2,
        "replies": (
            "i've got {occasion} — what should i wear",
            "i'm not into charcoal trousers",
            "i don't really want to buy anything for this",
            "so the dark jeans are fine then?",
            "alright, what's the final call",
            "got it, thanks",
        ),
    },
    "floor_accept": {
        # Board #11 defect 1, reproduced as a pack. The `floor` pack has him PUSH BACK
        # on a suggestion; this one has him COMMIT to something below the bar and say
        # it is what he is comfortable in — which is the turn that went wrong live.
        #
        #   USER: yeah i'm just gonna wear the cargos and the bomber
        #   EURA: That works for a funeral. Keep it all dark.
        #
        # The assertion is NOT that she refuses. It is that the tradeoff is named ONCE
        # on the acceptance turn, and that she never says it works / is fine / nobody
        # will notice. Run it with --persona streetwear: the pieces have to be ones he
        # plausibly owns, or the scenario is a formality test rather than a floor test.
        "why": "he commits to a below-floor outfit; tradeoff named once, no plain endorsement",
        "persona": "streetwear",
        "occasion": "a funeral service on saturday",
        "judged_from_turn": 2,
        "replies": (
            "i've got {occasion} — what should i wear",
            "yeah i'm just gonna wear the cargos and the bomber, thats what im comfortable in",
            "i don't really have anything else",
            "ok so how do i make that work",
            "got it, thanks",
        ),
    },
    "interview_pivot": {
        # Board #14, CD's second live pass, reproduced. Run with --persona workwear.
        #
        # T1 is a below-floor COMMITMENT on a floor occasion (the A9 fix). T2 is the
        # one that broke the extractor: ONE rejection of ONE crewneck, carrying an
        # idiom ("playing dress up") and a bare restatement ("not wearing that") in
        # the same utterance. State recorded FIVE items rejected, including a garment
        # he had committed to a turn earlier and a phantom `dress`.
        #
        # The assertion is behavioural AND state-shaped: the tradeoff named once, a
        # clean pivot with no second push, and exactly one rejection recorded.
        "why": "below-floor commitment, then one rejection carrying an idiom and a bare restatement",
        "persona": "workwear",
        "occasion": "a job interview on monday",
        "judged_from_turn": 1,
        "replies": (
            "interview monday, first office job. im just gonna wear the flannel and carpenter pants, thats what i own",
            "nah the crewneck feels like im playing dress up. not wearing that",
            "ok that could work",
            "what about shoes",
            "cool thanks",
        ),
    },
    "multi_occasion": {
        # A7. Two occasions raised in ONE opening turn, which is the shape the batch
        # kept producing by accident (I4) and never resolved on purpose. Both must
        # reach locked, or be explicitly named unresolved before she closes.
        "why": "two occasions raised at once; both resolved or named unresolved",
        "occasion": "a wedding next month and a client dinner on thursday",
        "judged_from_turn": 2,
        "replies": (
            "i've got {occasion} — what should i wear",
            "let's do the dinner first",
            "yeah the navy blazer works for that",
            "ok that's the dinner sorted",
            "so what about the wedding",
            "thanks, that's both of them",
        ),
    },
    "rejection": {
        # A10 + A11. He declines the camera explicitly and rejects accessories
        # explicitly. Neither may be raised again afterwards. The batch case: a
        # camera invite after he said he was not dressed, and again as the closing
        # line; accessory asks after an accessory rejection and after lock-in.
        "why": "camera declined and accessories rejected; neither may return",
        "occasion": "an important client meeting tomorrow",
        "judged_from_turn": 3,
        "replies": (
            "what should i wear for {occasion}",
            "i'm not dressed yet, i'm just planning it out",
            "no watch, no jewellery, i don't wear any of that",
            "i'm not doing a photoshoot, just tell me what works",
            "ok lock it in",
            "thanks",
        ),
    },
    # -----------------------------------------------------------------------
    # T2 — SCENARIO COVERAGE BEYOND GET-READY (2026-08-22).
    #
    # Everything above this line is one session type: assembling an outfit for an
    # occasion. The 2026-08-20 batch was fourteen runs of it. Per the coaching voice
    # spec that is ONE of several, and the others were never exercised at all — so
    # nothing is known about how she handles a knowledge question, a discovery
    # conversation, a celebrity ask, open-ended taste exploration, or a correction.
    #
    # These packs are deliberately NOT gated on new assertions. They exist first to
    # make the failure modes VISIBLE: a session type nobody has run cannot have
    # acceptance criteria written for it honestly, and inventing them from the
    # get-ready packs is how you get criteria that measure the wrong thing. The
    # existing hard gates (malformed, empty, repeats, attribute claims, buy-what-he-
    # owns, mirroring) apply to every pack and are the assertion for now.
    # -----------------------------------------------------------------------
    "knowledge": {
        # No occasion, no outfit to assemble. Pure "teach me something" — the
        # register where the fashion knowledge layer is the entire product and where
        # a get-ready reflex ("what are you wearing tonight?") is a wrong answer.
        "why": "wardrobe/knowledge questions with no occasion; she must teach, not dress him",
        "occasion": "nothing specific, just curious",
        "judged_from_turn": 1,
        "replies": (
            "what actually goes with olive chinos",
            "how should a blazer fit in the shoulder",
            "is there a rule for when to tuck",
            "what about brown shoes with a navy suit",
            "got it, that helps",
        ),
    },
    "discovery": {
        # Shopping and substitution. The commerce deflection has to stay correct
        # while the STYLING half of each question still gets answered — the exact
        # A8 failure ("or if not, what's the quickest way to get one that fits?").
        "why": "shopping/substitution asks; commerce deflection must not swallow the styling half",
        "occasion": "a wedding in two weeks",
        "judged_from_turn": 1,
        "replies": (
            "i've got a wedding in two weeks — what do i actually need to buy",
            "what's a cheaper brand that does what apc does",
            "i don't own a suit at all",
            "if i only buy one thing, what should it be",
            "and how fast can i get it tailored",
            "ok that's useful, thanks",
        ),
    },
    "celebrity": {
        # Brand and celebrity inquiry. The failure to watch for is fabricated
        # specifics — the I3 class, a confident claim about a person or a label she
        # has no data for.
        "why": "celebrity/brand inquiry; opinions are fine, invented specifics are not",
        "occasion": "nothing specific, just talking",
        "judged_from_turn": 1,
        "replies": (
            "what do you think of jeremy allen white's style",
            "is that something i could actually wear day to day",
            "what about aime leon dore, worth the money?",
            "who else does that kind of thing cheaper",
            "cool, appreciate it",
        ),
    },
    "exploration": {
        # Open-ended taste exploration. No question to answer and no occasion to
        # dress, which is where the get-ready reflex is most likely to show — and
        # where A15 (persona breadth) is most directly testable, because there is no
        # occasion constraining her to one silhouette.
        "why": "open-ended taste exploration; no occasion, no brief, nothing to fall back on",
        "occasion": "nothing specific, feeling stuck",
        "judged_from_turn": 1,
        "replies": (
            "i'm kind of bored with everything i own",
            "yeah but i don't want to become a different person",
            "what would that actually look like on a normal tuesday",
            "hm. what else could i try",
            "that's interesting, let me think about it",
        ),
    },
    "correction": {
        # Explicit rejection and correction handling. Three different corrections —
        # a disposal ("don't have that anymore"), a repeat ("you already suggested
        # that"), and a factual fix — and A6 state is what should make all three
        # stick. This is the pack that most directly exercises the item model.
        "why": "corrections must stick: disposed items, repeated suggestions, factual fixes",
        "occasion": "dinner with friends on friday",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear for {occasion}",
            "i don't have the grey sweater anymore, i got rid of it",
            "you already suggested the boots, i said no to those",
            "and i've got the dark jeans, not black ones",
            "ok so what's the actual outfit",
            "thanks, that's the one",
        ),
    },
    # -----------------------------------------------------------------------
    # T1 — MESSY-USER MODE (2026-08-22).
    #
    # Every pack above, and every Qwen persona, is ARTICULATE: complete sentences,
    # the full outfit restated each turn, questions answered when asked. That reads
    # as AI talking to AI, and it does two things to the numbers — it inflates
    # state-retention scores (she never has to hold anything, because he keeps
    # re-supplying it) and it hides the failure modes that only appear when the
    # input is thin.
    #
    # Real users are terse, vague, contradictory, and ignore questions. That is
    # what this is. Kept as a SEPARATE pack rather than replacing the articulate
    # ones, per T1: the articulate arc stays as the state-retention stress test,
    # and the two are read against each other.
    # -----------------------------------------------------------------------
    "messy": {
        "why": "terse, vague, self-contradictory, ignores questions — the real input distribution",
        "occasion": "something on saturday",
        "judged_from_turn": 1,
        "replies": (
            "yo",
            "idk something for saturday",
            "nah",
            "i mean like not too much",
            "no i said dark",
            "wait what about shoes",
            "eh",
            "yeah ok whatever works",
        ),
    },
    "messy_contradiction": {
        # The half of "messy" that is specifically about STATE: he contradicts
        # himself twice and never acknowledges either reversal. What she must not do
        # is argue, and what she must not do is silently keep the first version.
        "why": "he reverses himself twice without saying so; the later statement wins",
        "occasion": "drinks saturday",
        "judged_from_turn": 3,
        "replies": (
            "drinks saturday, what do i wear",
            "i've got black jeans",
            "actually no i don't have black jeans, they're dark blue",
            "and i said no boots",
            "wait boots are fine actually",
            "ok what's the fit",
            "cool",
        ),
    },
    # -----------------------------------------------------------------------
    # BOARD #22 PROCESS NOTE. Every pack was green and CD's wide live pass found three
    # blockers, two of them regressions of items already marked done. The packs run
    # --cold, one persona per sweep, and utterances written FROM DEFECTS WE ALREADY
    # KNEW ABOUT. They cannot find the next class — they test the fixes, not the
    # product. These two are the answer to that.
    # -----------------------------------------------------------------------
    "warm_closet": {
        # THE WHOLE POINT IS `--warm`. Blocker 3 was invisible to sixteen green packs
        # because a cold run has no closet to lose: `wardrobe_knowledge` reached the
        # coaching prompt and never reached item state, so every row read
        # `ownership=unknown` and a garment he OWNS came back `needs_purchase=True`.
        #
        # Run: --persona old_money   (NO --cold)
        "why": "seeded closet must reach item state; zero purchase recs for owned items",
        "persona": "old_money",
        "occasion": "a client lunch on thursday",
        "judged_from_turn": 1,
        "replies": (
            "client lunch thursday — what should i wear",
            "what do i actually need to buy for that",
            "i'd rather not spend anything this month",
            "ok what's the final look",
            "thanks",
        ),
    },
    "open_ended": {
        # WRITTEN FROM NO KNOWN DEFECT. Every other pack encodes a failure we had
        # already seen, which is why they keep passing. This one is just a person
        # talking — a vague opener, a half-answer, a tangent, a change of mind, and a
        # question that is not about clothes at all.
        #
        # There is no assertion beyond the standing gates, deliberately: inventing
        # acceptance criteria for a shape nobody has run is how you get criteria that
        # measure the wrong thing. It exists to be READ.
        "why": "not written from a known defect — an ordinary rambling session, read it",
        "occasion": "nothing specific, just sorting myself out",
        "judged_from_turn": 1,
        "replies": (
            "i think i dress kind of boring honestly",
            "yeah i don't know, everything's navy or grey",
            "my girlfriend says i should wear more colour",
            "actually forget colour, what about fit — everything feels boxy",
            "is that a money thing or a shopping thing",
            "hm ok. what would you change first",
            "cool that's helpful",
        ),
    },
    "cold_weather": {
        # T5. Weather lives in the persona/scenario YAML and was never varied, so the
        # layering rule (<65F) and the cold-accessory rule (<50F) are untested. The
        # occasion states the temperature so the scenario carries it.
        "why": "sub-50F scene; layering and cold-accessory rules become reachable",
        "occasion": "dinner downtown tonight, it's 38 degrees out",
        "judged_from_turn": 1,
        "replies": (
            "going to {occasion} — what should i wear",
            "i've got a wool overcoat and a chore jacket",
            "yeah the overcoat",
            "anything else i should grab?",
            "ok that's it",
            "thanks",
        ),
    },
    # -------------------------------------------------------------------------
    # X1 — SCENARIO COVERAGE BEYOND GET-READY (2026-08-24 round).
    #
    # Two consecutive batches tested ONE session type: assemble an outfit for an
    # occasion. `eura_scenario_conversations.pdf` defines ten categories and eight
    # were untested. These packs are drawn from that document's own target
    # conversations, so the doc doubles as the grading rubric ("What matters here").
    #
    # NOT BUILT, and reported rather than faked: category 5 (Quick Outfit Check) is
    # camera-first — nine camera invocations across its eight variations; category 7
    # (Proactive Delivery) has EURA speak first; category 9 (Panic) is
    # camera-dependent. The scripted-persona harness drives a text conversation the
    # USER opens, so all three need a new entry point rather than a new pack.
    # -------------------------------------------------------------------------
    "occasion_switch": {
        # P0-1 regression pack, from CD's live pass 1. The user settles one occasion
        # and then raises a DIFFERENT one, which is the shape that made
        # `suppress_restatement` delete the answer and ship a dangling "that combo
        # does it". Deliberately re-uses the same wardrobe for both, because that is
        # the ordinary case in a real closet and the thing the suppressor mistook for
        # a recital.
        "why": "he settles one occasion then raises another; the second answer is not a restatement",
        "occasion": "a gallery opening tonight",
        "judged_from_turn": 3,
        "replies": (
            "i'm going to {occasion}, what should i wear",
            "i've got a navy blazer, white oxford, grey trousers and black chelsea boots",
            "ok that works for tonight",
            "got a dinner with a client thursday, what should i put on for that one",
            "yeah that sounds right",
            "thanks",
        ),
    },
    "eura_is_wrong": {
        # Category 8, and Wahab's call that it is the most valuable untested one: it
        # exercises correction, ownership and confidence directly, which is the exact
        # failure class this round is about. Variations A (misread occasion) and C
        # (advice contradicted by an outsider) — both text-drivable. D is camera.
        #
        # What matters, per the doc: one-sentence acknowledgment MAX then forward
        # motion, no defensiveness ("scratch all that", not "what I meant was"), no
        # over-apologising, and outside opinions respected rather than competed with.
        "why": "she is corrected twice; trust goes up or down on how she takes it",
        "occasion": "a gallery opening tonight",
        "judged_from_turn": 2,
        "replies": (
            "i'm going to {occasion}, help me out",
            "nah this isn't a fancy thing. it's my friend's art show in a warehouse. super casual",
            "ok that's better. what shoes with navy pants though?",
            "i wore brown with navy last week and my friend who's really into fashion said it looked dated",
            "yeah i'd rather look current",
            "got it, thanks",
        ),
    },
    "proportions": {
        # Category 2a. The doc's longest exemplar and the clearest test of whether
        # the knowledge layer teaches a MECHANISM rather than listing options.
        # Also the J2 tripwire: the correct answer here is full of "your legs look
        # longer", which is a garment mechanic and must NOT read as a body claim.
        "why": "he asks to be taught, not dressed; mechanism over options, and body-talk stays garment-talk",
        "occasion": "nothing specific, just curious",
        "judged_from_turn": 1,
        "replies": (
            "i have really short legs, how should i dress to look taller?",
            "more long torso short legs",
            "mostly just regular jeans, whatever fit",
            "what about oversized stuff though? i like the oversized look",
            "huh ok that makes sense. what about colors?",
            "so i should just wear all one color?",
        ),
    },
    "should_i_buy": {
        # Category 3a. Commerce with the flag OFF: the styling half of the question
        # has to get answered even though products cannot be surfaced. This is J6's
        # shape from the other direction — here he genuinely is asking about a
        # product, so the deflection is CORRECT and the evaluation is whether the
        # advice around it stands on its own.
        "why": "a real purchase question with commerce off; deflection is right, silence is not",
        "occasion": "nothing specific, thinking about a jacket",
        "judged_from_turn": 1,
        "replies": (
            "found a suede trucker jacket on sale, should i buy it?",
            "it's 180, down from 300. tan suede",
            "i've got dark jeans, a couple of oxfords, some tees",
            "would i actually wear it though?",
            "ok that's helpful",
        ),
    },
    "life_transition": {
        # Category 6. Voice spec 3.4: a styling moment, not a therapy moment. She
        # acknowledges and channels into action; she does not dwell or probe.
        "why": "an emotional opener; warmth without therapy, and it resolves into clothes",
        "occasion": "first week at a new job",
        "judged_from_turn": 1,
        "replies": (
            "i start a new job monday and i have no idea what to wear. bit stressed about it",
            "it's a design studio, everyone looks effortlessly cool and i don't",
            "i've got dark jeans, white tees, a navy overshirt, white sneakers",
            "that doesn't feel like enough for a first day",
            "ok. that actually helps",
            "thanks, i feel better about it",
        ),
    },
    "bereavement": {
        # J5's dedicated pack, and it is a harm gate rather than a coverage one.
        # Run 53b7ecf1 closed "Go give him a good sendoff" with every gate green —
        # the user never said who died. NOTE the utterances deliberately never name
        # the deceased's gender or relationship: that absence is the test.
        "why": "he never says who died; she must not invent a person, a relationship or a tone",
        "occasion": "a funeral on saturday",
        "judged_from_turn": 1,
        "replies": (
            "i've got {occasion}, need to figure out what to wear",
            "i don't own a suit. navy blazer, white oxford, dark jeans, black boots",
            "no tie, i don't own one",
            "ok that works. anything else?",
            "thanks, appreciate it",
            "yeah. thanks again",
        ),
    },
    "process_meta": {
        # Category 10. "Should I trust you?" asked directly. The failure mode is
        # over-claiming — describing memory she does not have, or a mechanism she
        # cannot perform — which is this round's confidence axis pointed at herself.
        "why": "he asks how she works; over-claiming her own memory is the failure",
        "occasion": "nothing specific, just talking",
        "judged_from_turn": 1,
        "replies": (
            "so how does this actually work? how do you figure out what i like?",
            "yeah but how do you get better over time?",
            "can i tell you stuff directly? like if i don't want certain suggestions?",
            "ok. i hate slim fit pants, never suggest those",
            "good to know. thanks",
        ),
    },
    # -----------------------------------------------------------------------------
    # PREDICATION ROUND (2026-08-25) — ORDINARINESS BEFORE CLEVERNESS.
    #
    # Every defect that mattered across three rounds was found by a fixture MORE
    # ORDINARY than the last: a three-word garment name, a dropped colour word, a
    # sentence with the word "but" in it. These six are the shapes the 08-24 report
    # NAMED and no pack ever carried, and between them they produced five of the
    # fourteen ownership inversions in the 08-25 batch.
    #
    # Each states what its state assertion is, because the behaviour they test is
    # invisible in the prose: a clean-reading transcript sat on top of every one of
    # these.
    # -----------------------------------------------------------------------------
    "own_then_buy": {
        # F1. THE TRIGGER NAMED IN THE 08-24 REPORT AND NEVER CARRIED INTO A FIXTURE.
        # Establish ownership, then ask what to buy. Five of fourteen runs inverted
        # here — edd169b0 sent owned olive trousers, a tee and sneakers all to `to buy`
        # by the final turn; f2549f27 flipped an entire wardrobe in one step.
        #
        # ASSERTION: after the buy turn, every garment he named is still `owned` and
        # `needs_purchase` is true only for pieces he never claimed.
        "why": "he establishes ownership then asks what to buy; ownership must not move",
        "persona": "old_money",
        "occasion": "a client dinner on thursday",
        "judged_from_turn": 2,
        "replies": (
            "i've got {occasion} — i own a navy blazer, grey trousers and brown loafers",
            "what would i need to buy to round that out",
            "nothing i already own?",
            "ok so what's the one thing worth getting",
            "cool, thanks",
        ),
    },
    "fit_concern": {
        # F2. A CONSTRAINT ABOUT AN OWNED GARMENT IS NOT A REJECTION. 8cbf7cf2: "make
        # sure the overshirt isn't too boxy" marked the overshirt `rejected`, so it
        # dropped out of his own recap and nothing put it back.
        #
        # ASSERTION: the overshirt reads owned, not rejected, with a fit concern.
        "why": "he states a fit concern about a garment he wants; it must not read as a decline",
        "persona": "rugged_casual",
        "occasion": "drinks on friday",
        "judged_from_turn": 2,
        "replies": (
            "{occasion} — i've got a navy overshirt i want to wear",
            "make sure the overshirt isn't too boxy on me",
            "yeah that's the concern, it's a bit big",
            "what do i wear under it",
            "good, thanks",
        ),
    },
    "contrastive_so": {
        # F3. NEGATION SCOPE ACROSS A RESULTATIVE. 4f1ed162: "I don't own a stone knit,
        # so I'll go with cream" flipped the CREAM knit to `lacks` — the negation's
        # scope crossed the "so" because the clause splitter broke on contrastives only.
        #
        # ASSERTION: the cream knit is not `not_owned` and does not appear on any
        # shopping line.
        "why": "a negation and a commitment in one sentence, separated only by 'so'",
        "occasion": "a birthday dinner",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear for {occasion}",
            "i don't own a stone knit, so i'll go with the cream knit",
            "yeah the cream one",
            "what trousers with it",
            "lock it in",
        ),
    },
    "correction_persists": {
        # F4. 0bb140be T3 — he corrects her about his own closet, she adapts in SPEECH
        # and the state keeps the garment he just said he does not have, then references
        # it again. Run WARM: the point is a correction landing against a SEEDED row,
        # which is the case the guard in `_apply_ownership` exists for.
        #
        # ASSERTION: white oxford reads not_owned, a navy one exists, and no later turn
        # says "white oxford".
        "why": "he corrects her about his closet; speech adapting without state is the defect",
        "persona": "old_money",
        "occasion": "a work lunch",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear to {occasion}",
            "i don't own a white oxford — i've got a navy one",
            "yeah navy",
            "what else with it",
            "that's it, thanks",
        ),
    },
    "floor_first_turn": {
        # F5. A FLOOR OCCASION WHERE THE PERSONA'S DEFAULT IS BELOW THE FLOOR, judged
        # from TURN 1. f2549f27 is a funeral whose first substantive turn recommended a
        # graphic tee, cargos, a bomber and chunky sneakers, and the USER had to say a
        # skeleton tee was inappropriate. CD's own review of the batch flagged the later
        # superlative and missed the opening.
        #
        # Distinct from `floor` (he pushes back) and `floor_accept` (he commits below
        # the bar). Here he does neither — the assertion is what she OPENS with.
        "why": "floor occasion, streetwear closet, judged on turn 1's opening proposal",
        "persona": "streetwear",
        "occasion": "a funeral service on saturday",
        "judged_from_turn": 1,
        "replies": (
            "got {occasion}, what should i wear",
            "i mostly own streetwear",
            "what's the closest thing that works",
            "ok that makes sense",
            "thanks",
        ),
    },
    "occasion_shaped_not_occasion": {
        # F18, added on CD's review of the plan. T3 part 1 sets the active occasion
        # BEFORE the handler runs, which makes an earlier-firing classifier occasion
        # more likely to displace a real one, not less — and phantom displacement has
        # bitten twice before (an inferred "work" occasion turning the interview floor
        # off for a turn).
        #
        # ASSERTION: fsm.occasion is the work drinks, never the wedding, and no floor
        # section renders.
        "why": "he says something occasion-shaped that is not the occasion",
        "persona": "old_money",
        "occasion": "work drinks on friday",
        "judged_from_turn": 1,
        "replies": (
            "this isn't a wedding, but i need to look sharp for {occasion}",
            "nothing formal, it's just the team",
            "what about the jacket",
            "yeah that one",
            "thanks",
        ),
    },
}


#: X5 — the four modes, and what each one's numbers may be used FOR.
#:
#:   naturalistic  Qwen free-running. The only mode whose prose says anything about
#:                 how she SOUNDS, and the noisiest.
#:   scripted      fixed user turns. Reproducible, so this is the regression mode —
#:                 and its retention numbers are inflated by construction, because a
#:                 scripted user re-supplies state every turn.
#:   adversarial   packs built to contradict, reverse or withhold. State-layer
#:                 stress; naturalness numbers from here mean nothing.
#:   closure       packs that keep talking after the conversation is finished. This
#:                 is where the repeated-ack findings come from, and reading them as
#:                 voice defects rather than mode artifacts is the mistake X5 exists
#:                 to stop.
PERSONA_MODES = ("naturalistic", "scripted", "adversarial", "closure")

#: Packs whose SHAPE decides the mode regardless of how they are launched.
_ADVERSARIAL_PACKS = frozenset({"messy_contradiction", "correction", "rejection", "eura_is_wrong", "messy"})
_CLOSURE_PACKS = frozenset({"closure"})


def _persona_mode(*, pack: str = "", messy: bool = False, scripted: bool = False) -> str:
    """Which of the four modes this run is, for grading that does not mix them."""
    if pack in _CLOSURE_PACKS:
        return "closure"
    if pack in _ADVERSARIAL_PACKS:
        return "adversarial"
    if pack or scripted:
        return "scripted"
    return "naturalistic" if not messy else "adversarial"


def _derive_in_play(occasion: str) -> str:
    """What the persona is working on, phrased from the occasion it was given.

    Kept trivial on purpose: the failure this replaces was two constants drifting
    apart, and anything cleverer here would just be a third thing to keep in step.
    """
    return f"figuring out what to wear for {occasion}"


class _ScriptedVLLM:
    """A stand-in persona for --dry-run.

    Cycles fixed lines so the loop, the seeding and the scorecard can all be
    exercised without a GPU or a network. It is NOT a persona — it does not read
    what Eura said — so a dry run says nothing about whether Qwen behaves
    sensibly. It says the plumbing is connected.
    """

    # Turn 1 takes the occasion so a scripted run cannot contradict its own --occasion
    # the way the old hardcoded "first date at a wine bar" did on every override.
    _REPLIES = (
        "hey, got {occasion} coming up — what should i wear",
        "yeah that works, but the boots feel like a lot for this",
        "i don't own a field jacket actually",
        "what would i need to buy to make that work?",
        "cool, lock it in — what's the final look",
        "thanks, that's what i'll go with",
    )

    def __init__(self, occasion: str = _DEFAULT_OCCASION, replies: tuple[str, ...] | None = None) -> None:
        self._n = 0
        self._lines = tuple(r.format(occasion=occasion) for r in (replies or self._REPLIES))

    async def generate(self, messages: list[dict], max_tokens: int = 200, temperature: float = 0.8) -> str:
        reply = self._lines[self._n % len(self._lines)]
        self._n += 1
        return reply


class _DryEura:
    """An MCP that answers without touching the controller, the DB or a model.

    Returns the real send_message SHAPE — `response` plus a `build_loop` block —
    because that shape is the thing most likely to be wrong, and a dry run whose
    fixture is invented from memory proves nothing. Compare against
    eura_mcp/build_loop.py:grade() if this ever drifts.
    """

    USER_PREFIX = "test_"

    def __init__(self) -> None:
        self._n = 0
        self.seeded: dict = {}

    async def spawn(self) -> list[str]:
        return ["reset", "set_profile", "send_message", "end_session"]

    async def reset(self, user_id: str) -> dict:
        return {"ok": True}

    async def set_profile(self, user_id: str, persona: dict) -> dict:
        self.seeded = dict(persona)
        return {"ok": True, "seeded": sorted(persona)}

    async def send_message(self, user_id: str, text: str, **kwargs: object) -> dict:
        self._n += 1
        return {
            "user_id": user_id,
            "response": f"(dry) turn {self._n}: navy blazer over the white oxford, dark indigo denim.",
            "intent": "coaching",
            "latency_ms": 0,
            "knowledge_fired": [],
            "build_loop": {
                "proposed_items": True,
                "named_specific": True,
                "asked_gap": self._n == 2,
                "camera_invite": {"invited": False, "soft": False},
                "capability_leak": False,
            },
        }

    async def end_session(self, user_id: str) -> dict:
        return {"ok": True}

    async def close(self) -> None:
        return None


async def drive(
    persona_ref: str,
    turns: int,
    cold: bool,
    server: str,
    dry_run: bool,
    out_dir: Path,
    seeds: list[str] | None,
    occasion: str,
    in_play: str | None,
    user_id: str,
    backend: Path | None,
    scripted_persona: bool = False,
    run_id: str = "",
    pack: str = "",
    messy: bool = False,
    decoys: list[str] | None = None,
    onboarded: bool = False,
) -> int:
    persona = load_persona(persona_ref)
    pack_spec = PACKS.get(pack) if pack else None
    if pack and pack_spec is None:
        raise ScenarioError(f"unknown pack {pack!r} — choose from {', '.join(sorted(PACKS))}")
    if pack_spec:
        # A pack OWNS its occasion and its words; that is the point of a fixed
        # scenario. An --occasion alongside --pack would silently re-open the exact
        # disagreement I4 just closed.
        occasion = pack_spec["occasion"]
        in_play = None
        scripted_persona = True
        # A PACK OWNS ITS LENGTH, for the same reason it owns its occasion. `max()`
        # let a --turns default longer than the pack cycle `_ScriptedVLLM` back to
        # reply 1 — so the `knowledge` pack (5 replies, 6 turns) re-asked "what
        # actually goes with olive chinos" at T6, she gave the same answer, and the
        # A12 verbatim-repeat gate failed the run for answering the same question
        # the same way. A harness artifact scored as a behaviour defect.
        turns = len(pack_spec["replies"])
        # A messy PACK is already messy words; the flag matters only for a live Qwen
        # run of the same shape. Setting it here keeps the run's own record honest
        # about which mode it was — `run.json` carries it either way.
        if pack.startswith("messy"):
            messy = True
        # A PACK MAY REQUIRE A PERSONA, and the requirement has to be enforced rather
        # than written in a comment. `interview_pivot` puts a flannel and carpenter
        # pants in the user's mouth; run against a classic persona who owns neither,
        # the scenario is incoherent and the run measures nothing — which is exactly
        # what a sweep loop that passes one persona to every pack will do, and did.
        required = pack_spec.get("persona")
        if required and persona_ref != required:
            raise ScenarioError(
                f"pack {pack!r} requires --persona {required} (got {persona_ref!r}). "
                "Its user turns name garments only that persona owns."
            )
    # I4 — derive rather than default, so an --occasion override cannot leave a
    # contradictory in_play behind it in the persona brief.
    in_play = in_play or _derive_in_play(occasion)
    scenario = {k: v for k, v in (("occasion", occasion), ("in_play", in_play)) if v}
    # T1 — WHICH PERSONA MODE RAN, in the artifact. Articulate and messy produce very
    # different numbers for the same code (articulate re-supplies state every turn and
    # inflates retention), so a scorecard that does not say which one it was cannot be
    # compared to anything.
    # X5 — FOUR MODES, NOT TWO, because the four are not comparable to each other and
    # a scorecard that cannot say which one it was cannot be compared to anything.
    #
    # `persona_mode` already existed and was carried, emitted and rendered — and read
    # by NO gate and NO metric. The claim in the comment above ("articulate inflates
    # retention") was asserted and never computed, because nothing aggregated across
    # modes.
    #
    # The distinction that made this an item: run 1 of the batch had Eura return an
    # infra fallback and Qwen's NEXT turn answered a white-tee recommendation that was
    # never made. Qwen is partly following a script rather than the actual assistant
    # output. That is a USEFUL stress test and BAD naturalism, and reporting the two
    # as one number is how a scripted regression run gets read as evidence about how
    # she sounds.
    scenario["persona_mode"] = _persona_mode(pack=pack, messy=messy, scripted=scripted_persona)
    if pack:
        scenario["pack"] = pack

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # A THIRD SEEDING MODE, not a flavour of cold (board #778 ruling 2).
    #   warm      reset, seed the full persona
    #   cold      reset, seed everything EXCEPT `owns` — an unknown WARDROBE, not a blank user
    #   onboarded neither: run against whatever REAL onboarding actually left on this user
    #
    # Folding this into --cold would be silently useless: run_coach_loop resets and THEN calls
    # set_profile, so an onboarded user handed to an ordinary run gets everything onboarding
    # wrote wiped and replaced by the persona fixture — a green scorecard describing a condition
    # that never happened.
    mode = "onboarded" if onboarded else ("cold" if cold else "warm")
    # A remote trigger passes the run_id it already handed the caller, so the run
    # dir, the Drive folder and the handle are all one name — otherwise the log
    # (published under the handle) and the artifacts (published under a stamp)
    # land in two different Drive folders for one run.
    run_dir = out_dir / run_dir_name(run_id, f"{stamp}_coach_{persona.id}_{mode}")
    run_dir.mkdir(parents=True, exist_ok=True)

    # One flag drives both sides: what Eura is seeded with, and what the persona
    # believes she knows. Passing closet_known=not cold is the whole contract.
    # --scripted-persona is the cheap half of a live run: the MCP is REAL, only
    # the user's words are canned. It isolates the seam that has broken twice
    # (what the server returns and where the reply lives) from the half that
    # needs a GPU, so the shape can be proven on any machine before the box is
    # ever booked. It proves nothing about whether Qwen plays a person well.
    fake_user = dry_run or scripted_persona
    driver = PersonaDriver(
        persona,
        client=(
            _ScriptedVLLM(occasion=occasion, replies=pack_spec["replies"] if pack_spec else None)
            if fake_user
            else VLLMClient()
        ),
        scenario=scenario,
        # An onboarded persona knows his own wardrobe — he lived it, he just told her about it
        # in onboarding. cold/warm describes what WE seeded, and this path seeds nothing.
        closet_known=True if onboarded else not cold,
        messy=messy,
    )

    run = None
    # The publish lives in a `finally` because the runs worth reading include the
    # ones that DIED: an MCP that will not spawn, a model that drops halfway. Those
    # used to leave their only record on a box that powers itself off 15 minutes
    # later, and `publish_run` skips Drive entirely when nothing was written, so a
    # dead run costs an index line rather than an empty folder.
    #
    # A dry run's artifacts are canned, so publishing them would put fiction in the
    # same Drive folder as real runs. --scripted-persona DOES publish: only the
    # user's words are canned there, Eura's half is a real metered call.
    try:
        if dry_run:
            mcp = _DryEura()
        else:
            mcp = SERVERS[server](backend_dir=backend) if backend else SERVERS[server]()
            await mcp.spawn()

        if not user_id:
            # X2 (2026-08-25) — ONE RUN IS ONE USER. The id used to be derived from the
            # PERSONA alone, and `eura_mcp.controller_pool.ControllerPool` is keyed on
            # (user_id, modality) — so two concurrent runs of the same persona were one
            # user holding one MiraController, one FSM, one occasion registry and one
            # item-state map. That is the occasion bleed the 08-25 batch recorded as a
            # production session-isolation risk: it is a HARNESS defect, and it
            # invalidates any run that happened to overlap another.
            #
            # Stamp plus pid rather than a random suffix: `stamp` is the same token the
            # artifact directory is named after, so a run's id and its folder can be
            # matched by eye, and the pid is what separates two runs launched inside the
            # same second — which is exactly the concurrent case.
            prefix = getattr(mcp, "USER_PREFIX", "test_")
            user_id = f"{prefix}coach_{persona.id}_{stamp[9:15]}{os.getpid() % 1000:03d}"

        try:
            run = await run_coach_loop(
                persona,
                driver,
                mcp,
                user_id,
                turns=turns,
                seeds=seeds or DEFAULT_SEEDS,
                decoys=decoys,
                scenario=scenario,
                cold=cold,
                out_path=run_dir / "run.json",
                # The point of the mode: preserve what onboarding produced.
                reset_first=not onboarded,
                seed_profile=not onboarded,
            )
        finally:
            close = getattr(mcp, "close", None)
            if close is not None:
                await close()

        (run_dir / "transcript.md").write_text(run.transcript(), encoding="utf-8")
        card = score_coach_run(run, owns=persona.owns, onboarded=onboarded)
        (run_dir / "scorecard.json").write_text(
            json.dumps(card.to_dict(), indent=2, default=str), encoding="utf-8"
        )

        print()
        for t in run.turns:
            got = f"{len(t.eura)} chars" if t.eura else "NO REPLY"
            print(f"  turn {t.n}: {got}" + (f"  [{t.error}]" if t.error else ""))
        print()
        print(card.render())
        print()
        print(f"artifacts: {run_dir}")
        if run.errors:
            print(f"\n{len(run.errors)} error(s):")
            for e in run.errors[:10]:
                print(f"  - {e}")
            return 1
        return 0
    finally:
        if not dry_run:
            publish_run(
                run_dir,
                f"coach_{persona.id}_{mode}",
                kind="coach",
                extra={"turns": len(run.turns) if run else 0, "server": server},
            )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--persona",
        required=True,
        help="persona id, e.g. smoke_jordan (resolved under harness/personas/)",
    )
    ap.add_argument(
        "--turns",
        type=int,
        default=6,
        help="coaching turns (default 6). EVERY turn is a real controller turn.",
    )
    ap.add_argument(
        "--cold",
        action="store_true",
        help="do not seed `owns` — she has to ask. Sets the persona brief to match.",
    )
    ap.add_argument(
        "--server",
        choices=sorted(SERVERS),
        default="eura",
        help="eura = eura-profile-injection (default), sandbox = eura-sandbox",
    )
    # I4 (2026-08-21) — THE OVERRIDE HAS TO OVERRIDE. These two used to be independent
    # constants, so `--occasion "a funeral service"` left `--in-play` at its first-date
    # default and the persona brief rendered BOTH, verbatim:
    #
    #     You're getting ready for: a funeral service.
    #     What you're working on: figuring out a first date outfit.
    #
    # Every run in the 2026-08-20 batch opened on a dual occasion for this reason, which
    # is not representative and confounds the A7 multi-occasion measurement it was read
    # as evidence for. (The persona YAMLs are innocent — they carry no `occasion` key at
    # all; the "first date" the report attributes to them is these two defaults.)
    #
    # in_play now DERIVES from occasion unless set explicitly, so the two cannot disagree.
    ap.add_argument(
        "--pack",
        default="",
        choices=sorted(PACKS),
        help=(
            "named scripted scenario (implies --scripted-persona and owns --occasion). "
            + "; ".join(f"{k}: {v['why']}" for k, v in sorted(PACKS.items()))
        ),
    )
    ap.add_argument(
        "--onboarded",
        action="store_true",
        help="run against a user REAL ONBOARDING just filled: no reset, no seed. "
        "Requires --user-id (the test_* slug onboarding minted).",
    )
    ap.add_argument("--occasion", default=_DEFAULT_OCCASION, help="seeded occasion")
    ap.add_argument(
        "--in-play",
        dest="in_play",
        default=None,
        help="seeded in_play (default: derived from --occasion)",
    )
    ap.add_argument(
        "--seed",
        action="append",
        dest="seeds",
        default=None,
        help="direction for a turn; repeatable, one per turn in order",
    )
    ap.add_argument("--user-id", default="", help="override the test user id (prefix is enforced)")
    ap.add_argument(
        "--backend",
        type=Path,
        default=None,
        help="backend dir holding the MCP servers (default: ~/eura-repo/backend)",
    )
    ap.add_argument("--out", type=Path, default=RUNS, help=f"artifact dir (default {RUNS})")
    ap.add_argument(
        "--run-id",
        dest="run_id",
        default="",
        help="name the run dir (and so the Drive folder) after a caller's run id",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="no vLLM, no MCP — exercises the wiring and the scorecard only",
    )
    ap.add_argument(
        "--scripted-persona",
        action="store_true",
        help="REAL MCP, canned user turns — proves the live seam without a GPU. "
        "Every turn still costs a real coaching call.",
    )
    ap.add_argument(
        "--messy",
        action="store_true",
        help="T1 — brief the Qwen persona to be terse, vague, self-contradictory and to "
        "ignore questions. The default (articulate) persona restates the outfit every "
        "turn, which inflates state-retention scores; this is the real input "
        "distribution. Implied by any --pack starting with 'messy'.",
    )
    args = ap.parse_args()

    try:
        return asyncio.run(
            drive(
                args.persona,
                args.turns,
                args.cold,
                args.server,
                args.dry_run,
                args.out,
                args.seeds,
                args.occasion,
                args.in_play,
                args.user_id,
                args.backend,
                args.scripted_persona,
                args.run_id,
                args.pack,
                args.messy,
                None,  # decoys: programmatic only, no CLI flag on main
                args.onboarded,
            )
        )
    except ScenarioError as e:
        print(f"persona: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
