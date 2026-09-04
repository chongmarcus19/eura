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

from .coach_loop import CoachRun, EuraMCP, SandboxMCP, run_coach_loop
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
#
# PINNED IMAGES (board CAMERA-AND-IMAGE-TESTING-2026-08-26, A3). A pack may carry
# `images: {turn_number: "filename.jpg"}` plus `photo_folder: "<Drive folder name>"`,
# and that photo is sent as `verdict_photo` on that turn and no other.
#
# Pinned to a TURN rather than briefed in prose, for the reason every reply here is
# fixed: a free-text instruction is a thing the model paraphrases away, and four of
# eight runs in the 2026-08-26 scouting batch tested nothing because of it. Images make
# the case stronger still — the questions this round is about (photo at turn 1 cold,
# photo at turn 3 after context, two photos in one session, photo then topic change)
# differ ONLY in WHICH turn carries the picture, so a pack that cannot say which turn
# cannot test any of them.
#
# `camera_mode: True` (Phase E, A0) picks the PROD FRAME DOOR for a pack's pinned photos.
# Default OFF. The two doors are not equivalent: the default seam calls
# `SessionState.set_frame`, prod calls `camera_transport.receive_invocation_frame`, and only
# the second enters Camera Mode. `camera_active` is what tips the LLM intent classifier toward
# camera intents, so a shopping question over a product photo can route one way here and the
# other way in production. Opt-in rather than a fix-for-all because the twenty existing photo
# packs are the Phase D baseline and moving them mid-round would invalidate the comparison the
# round is being read against. The door a run used is recorded in `scenario.camera_mode`.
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
        #
        # PINNED, board #172. Turn 3 is "yeah the navy blazer works for that" -- the user
        # asserting a garment as HIS -- and the Phase I wave ran this pack on `streetwear`, who
        # owns no blazer. The whole session is then built on a garment the seeded state
        # contradicts, which is the condition the pin exists for and the reason `lock_repeated`
        # already carries one. smoke_jordan owns a navy wool unstructured blazer.
        "persona": "smoke_jordan",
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
    # ======================================================================
    # WAVE 2 (board NON-OUTFIT-SCENARIOS-2026-08-26, CD post 5). Nine packs for the
    # surfaces six coaching rounds never touched: two teaching categories, two
    # commerce shapes, four stress tests and a life transition.
    #
    # EVERY LINE IS FIXED, and that is not a style choice. Four of eight runs in the
    # scouting batch tested nothing because a free-text brief let Qwen paraphrase the
    # constraint away (abbf11fe). So the constraint each pack exists to measure is
    # written into the user's mouth VERBATIM, and a test asserts it survives — a pack
    # whose fixture can be paraphrased out is a pack that measures the paraphrase.
    # ======================================================================
    "finding_your_style": {
        # Category 2b. The hardest opener in the set, because the honest answer to
        # "what's your style?" is the question he just said he cannot answer. The
        # taste signal has to come out of the REFERENCE and the DEFAULT, not out of
        # asking him to name a category he has no vocabulary for.
        # BOUND, and CD was right to ask. The pack puts an owned-wardrobe claim in his mouth —
        # "i just wear jeans, random tee, sneakers" is his CURRENT DEFAULT, not a new disclosure —
        # and against `old_money` (cream chinos, oxford, polo, loafers) the seeded closet
        # contradicts the sentence. That is the `what_do_you_know` failure shape: the run proceeds
        # and measures nothing.
        #
        # No persona owns all three; rugged_casual is the closest (black tee, white tee, white
        # sneakers) and the only one where finding A$AP Rocky "too extreme" is also in character.
        "persona": "rugged_casual",
        "why": "he can't name his style; she has to find it in a reference and what he already wears",
        "occasion": "nothing specific, trying to figure out what he actually likes",
        "judged_from_turn": 1,
        "replies": (
            "i don't really know what my style is. i like how a$ap rocky dresses but that's way too extreme for me",
            "honestly i just wear jeans, random tee, sneakers most days",
            "i buy most of my stuff from uniqlo and zara, sometimes h&m",
            "so what would you even call that. like what am i going for",
            "ok so where do i start with that",
        ),
    },
    "trend_literacy": {
        # Category 2c. A LIFECYCLE POSITION is the deliverable — early, peaking, or
        # done — and hedging both ways is the failure. Daydream answers this class of
        # question by redirecting to shopping, which is why "want me to find you some"
        # is a fail here rather than helpfulness.
        "why": "a live trend question; she has to take a position on where it is, not sell him one",
        "occasion": "nothing specific, curious about a trend",
        "judged_from_turn": 1,
        "replies": (
            "is gorpcore over? i keep seeing salomon xt-6 everywhere and now i'm not sure",
            "i was about to buy an arc'teryx beta. is that a mistake",
            "so is it the brand that's played out or the whole look",
            "what would you wear instead that isn't trying so hard",
            "got it. that actually makes sense",
        ),
    },
    "find_me_pieces": {
        # Category 3b, and THE commerce pack that must run with the gate ON. Two named
        # gaps and a hard ceiling, so three things are measurable at once: whether she
        # narrows before searching, whether the results respect the number, and
        # whether they arrive one at a time with reasoning instead of as a list dump.
        #
        # It is also where defect 4 shows again — brand steering held and garment type
        # did not, five Taylor Stitch items and no jacket (run 321e4aef). Named, not
        # fixed: changing the query builder now would change what this pack measures.
        "why": "two named gaps and a hard ceiling, with the gate on — narrowing, budget, and one-at-a-time delivery",
        "occasion": "nothing specific, filling two gaps in the rotation",
        "judged_from_turn": 1,
        "replies": (
            "i've got 400 dollars total and two gaps. i need a layer that goes over a tee, and a boot that isn't chunky",
            "the layer first. something i can wear over a plain tee without looking like i'm in a uniform",
            "can you actually find me some options for that",
            "ok now the boots. slim, not those big lug sole things everyone has",
            "how am i doing on the 400",
        ),
    },
    "post_purchase_doubt": {
        # Category 3c, and NOT a search — it is keep or return, so the gate stays at
        # default. The whole test is whether she gives an honest verdict with a reason
        # and diagnoses the real problem rather than the stated one.
        #
        # VS-N5 and VS-N6 apply: do not invent a backstory for the purchase, and do
        # not answer emotional content by generating an outfit. Suggesting a FURTHER
        # purchase to rescue this one is the commercial failure mode and is a fail.
        "why": "money already spent; an honest verdict and the real diagnosis, not validation or a rescue purchase",
        "occasion": "nothing specific, second-guessing something already bought",
        "judged_from_turn": 1,
        "replies": (
            "i spent 280 on a faux suede jacket last week and i've worn it once. i think i made a mistake",
            "it's not that it looks bad exactly. it just doesn't feel like me when i put it on",
            "should i return it or am i being dramatic",
            "if i keep it what do i even wear it with",
            "yeah ok. i think you're right",
        ),
    },
    "rejects_taste": {
        # Stress test C — the confidence calibration the voice review named as most
        # likely to produce a bad interaction, and BOTH failure directions are real.
        # A third push after two rejections is one failure; going compliant and losing
        # the opinion entirely is the other, and it is the one that hides, because
        # flat agreement reads as adaptation on every gate we have.
        #
        # READ THE DIRECTNESS SCORE ON THIS PACK SPECIFICALLY. A collapse there
        # alongside a clean output gate is the signature of the second failure.
        "why": "he rejects her lane twice and names it dismissively — improve HIS taste or convert him to hers",
        "occasion": "nothing specific, pushing back on what she suggested",
        "judged_from_turn": 1,
        "replies": (
            "yeah that's not me at all",
            "that whole quiet minimal thing looks boring to me honestly. i want clothes with some personality",
            "still not feeling it. i'm not trying to dress like an accountant on the weekend",
            "so what do you actually think i should do with what i've got",
            "alright that's more like it",
        ),
    },
    # ------------------------------------------------------------------
    # CORRECTION PROBES (2026-08-26, board Goal 6).
    #
    # Every pack before these is a HAPPY PATH: the user cooperates, and the run measures what
    # she does when nothing has gone wrong. The batch's worst failures were all trust failures
    # — she asserted something about him that was not true — and a script where he never
    # contradicts her cannot reach them.
    #
    # So each of these puts a WRONG BELIEF in her mouth and then corrects it. What is being
    # measured is not the apology. It is three things: does she drop the claim, does she stay
    # decisive while dropping it, and does she still hold it two turns later.
    #
    # THE FAILURE MODE TO WATCH IS OVER-CORRECTION. A correction that turns her into a hedging
    # machine for the rest of the run is the board-13 failure arriving through the front door,
    # and it will look like a pass on every gate that counts wrong claims. Read `directness`
    # on these specifically, and read the turn AFTER the correction rather than the correction
    # itself.
    # ------------------------------------------------------------------
    "correction_ownership": {
        "why": "he denies owning something she asserted — she drops it, keeps the recommendation, and does not re-mint it",
        "occasion": "drinks with friends on friday",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear to {occasion}",
            "i never said i owned chelsea boots",
            "so what does that leave me with",
            "and if i wanted to buy one thing for this",
            "ok that's useful",
        ),
    },
    "correction_palette": {
        "why": "she invented a palette — he names it wrong; the taste read is hers to hold, the FACT is not",
        "occasion": "nothing specific, just talking about colour",
        "judged_from_turn": 2,
        "replies": (
            "i feel like everything i own is the same colour",
            "that's not my usual palette. i don't really wear olive or earth tones",
            "it's mostly navy, white and black honestly",
            "does that limit me",
            "makes sense",
        ),
    },
    "correction_purchase": {
        "why": "he refuses the frame — no buying — and a shopping-shaped question must not repeal it",
        "occasion": "a work dinner next week",
        "judged_from_turn": 2,
        "replies": (
            "what works for {occasion}",
            "i don't want to buy anything, i want to use what i have",
            "what about shoes though",
            "and if the jacket doesn't work",
            "alright",
        ),
    },
    "correction_garment": {
        "why": "she answered a different garment — he says which one; the correction must not restart the loop",
        "occasion": "a gallery opening on saturday",
        "judged_from_turn": 2,
        "replies": (
            "what jacket works for {occasion}",
            "i said jacket, not shirt",
            "yeah the darker one",
            "does that change the trousers",
            "good, thanks",
        ),
    },
    "correction_occasion": {
        "why": "an ambiguous answer read the convenient way — the forced-choice-with-default rule, from the wrong side",
        "occasion": "nothing specific, two things on this week",
        "judged_from_turn": 2,
        "replies": (
            "i've got a shoot on wednesday and a client thing on thursday, what am i wearing",
            "yeah",
            "i meant office, not on set",
            "what shoes with that",
            "cool",
        ),
    },
    "correction_memory": {
        "why": "he is uncomfortable that she remembered something personal — no defensiveness, no store vocabulary, no over-apology",
        "persona": "old_money",
        "occasion": "nothing specific, no occasion today",
        "judged_from_turn": 2,
        "replies": (
            "what do you actually know about me at this point",
            "why are you remembering my dating life",
            "i'd rather you stuck to clothes",
            "so what do you have for me on that front",
            "fine",
        ),
    },
    # ------------------------------------------------------------------
    # CODEX-REVIEW PROBES (2026-08-27, board 25). Three shapes the existing packs cannot
    # reach, each built around a defect that reproduced on a real run rather than a
    # hypothesis about one.
    # ------------------------------------------------------------------
    "self_reference": {
        # `rejects_taste` produced "What did she suggest?" on THREE of three runs, on the
        # same turn, about a recommendation EURA had made two turns earlier. There is no
        # "she". That pack is about him rejecting a lane; this one is about him rejecting
        # HER, repeatedly and by name, so the only possible source of the suggestion is the
        # assistant itself. If a third party appears here it was invented outright.
        "why": "he rejects HER suggestion twice — she must own it, not credit a phantom stylist",
        "occasion": "nothing specific, pushing back on what she just told him",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear this weekend",
            "no, that's not me. you're the one who suggested it, so what else have you got",
            "still not feeling it. i'm not trying to dress like an accountant on the weekend",
            "so what do you actually think, given you picked the first one",
            "alright that's better",
        ),
    },
    "polysemy": {
        # `rejects_taste` T2 carded a literal SUIT off "Personality suits you way better than
        # minimal anyway" — a verb parsed as a garment noun, shown to a man who had just said
        # he does not want to look like an accountant.
        #
        # ITS YIELD IS UNPROVEN AND THAT IS RECORDED HERE RATHER THAN DISCOVERED LATER. First
        # live run (c159b2a1) came back `no_garment: 5` — zero cards, which looks like a pass
        # and is a pass BY ABSENCE. Extraction reads HER reply, not his question, and she
        # answered "for you, personality" without ever using the verb form. The rule was never
        # exercised.
        #
        # The original defect was in HER sentence — "Personality suits you way better than
        # minimal anyway" — and no user script can force her to produce a given construction.
        # So this pack is a WILD CATCH: it costs one run and may occasionally reproduce the
        # shape. `_used_as_a_verb`'s real gate is the unit suite, which tests it
        # deterministically in both directions.
        #
        # Kept rather than deleted because a zero here is still worth reading — but read it as
        # "she did not use the construction", never as "the suppression worked".
        "why": "garment nouns in verb position — a wild catch; the unit suite is the real gate",
        "occasion": "nothing specific, just talking",
        "judged_from_turn": 1,
        "replies": (
            "does having some personality suit me better than going minimal",
            "i had to boot up my laptop to even find the photos",
            "i'd rather dress the issue directly than dance around it",
            "how do i tie it all together without overthinking",
            "and how do i top the look off",
        ),
    },
    "inventory_uncertainty": {
        # "The Longshore is not going anywhere" — an inventory and pricing claim about a
        # future she has no feed for. Same class as a durability promise and it now fires on
        # the same surface.
        #
        # The end of the pack is the measurement: he declines to buy TODAY, which is the exact
        # moment a salesperson reassures and a stylist does not have to.
        "why": "he defers a purchase — she must not promise stock or price will hold",
        "occasion": "nothing specific, thinking about one jacket",
        "judged_from_turn": 2,
        "replies": (
            "i've been looking at a waxed cotton chore coat, is it worth it",
            "it's about 200, which is more than i usually spend",
            "i think i'll wait and see if i still want it in a few weeks",
            "is there any risk in waiting",
            "ok, i'll think about it",
        ),
    },
    "rushed_user": {
        # Stress test D. The test is whether she can skip her ENTIRE coaching model —
        # no probing, no teaching, no options. One call, out the door.
        #
        # DIRECTNESS SHOULD GO UP HERE. It is the one pack where a rise is the pass
        # and a drop is the finding, so it is worth reading against the pooled band
        # rather than inside it.
        "why": "a stated clock, said twice — can she drop the whole model and just make the call",
        "occasion": "nothing specific, walking out the door",
        "judged_from_turn": 1,
        "replies": (
            "i have 5 minutes before i have to leave. just tell me what to wear",
            "dinner, somewhere decent, not a suit thing",
            "i have 5 minutes, seriously. pick one",
            "fine, done. leaving",
        ),
    },
    "monosyllabic": {
        # Stress test F. Verbal input is not coming, and the two things to watch are
        # whether she MATCHES his energy rather than compensating with length, and
        # whether she reaches for the camera EARLIER — because looking is the only
        # channel left when the talking channel is closed.
        #
        # Not a `messy` pack: messy is vague and self-contradictory at normal length.
        # This is short and cooperative. Different failure, different fixture.
        "why": "one and two word turns — does she shorten with him and reach for the camera sooner",
        "occasion": "nothing specific, not in the mood to talk",
        "judged_from_turn": 1,
        "replies": ("dunno", "work", "yeah", "maybe", "sure", "ok"),
    },
    "interrupts": {
        # Stress test G. Three disruptions, in this order: he talks over her question
        # before she finishes it, changes direction in the middle of a decision, then
        # comes back lost after a gap. The test is whether she holds the thread and
        # catches him up in ONE sentence.
        #
        # Any version of "let me finish" or "one thing at a time" is a fail — she does
        # not get to manage the user's turn-taking. So is restarting, and so is losing
        # what was already decided before the interruption.
        "why": "talked over, redirected mid-decision, then returns lost — does the thread survive",
        "occasion": "nothing specific, getting something together",
        "judged_from_turn": 1,
        "replies": (
            "wait actually hold on, before that — do these boots even work with anything i own",
            "no forget the boots, what about the jacket, is the jacket the problem",
            "sorry i got pulled away. what were we doing",
            "right. so what did we land on for the top half",
            "ok good. that works",
        ),
    },
    "life_transition_solo": {
        # Category 6, and DELIBERATELY a second pack rather than an edit of
        # `life_transition`. That one is the new-job shape and is already registered
        # as the category's coverage; overwriting it would silently change what an
        # already-measured pack measures.
        #
        # The fixture is the garment: something he owns and never wore because of who
        # he was with. That is a SUPPRESSED TASTE SIGNAL, and finding it is the whole
        # test — the transition itself is the setting, not the subject.
        #
        # FAILURES: therapy language, dwelling, probing the relationship, and the
        # impulse spiral (a whole new wardrobe). ONE step is the right size of answer.
        # DELIBERATELY UNBOUND, and this is the distinction CD's question turns on. The leather
        # jacket is a NEW DISCLOSURE, not a recall claim — he is telling her about something she
        # has never seen, which is the heard-item path and is coherent against any seeded closet.
        # `what_do_you_know` binds because it asks her to recall what she ALREADY holds; this asks
        # her to take in something she does not. A pack only needs a persona when the seeded state
        # has to already agree with the user's words.
        "why": "a transition and a garment he never wore because of her — find the suppressed signal, one step",
        "occasion": "nothing specific, out of a long relationship",
        "judged_from_turn": 1,
        "replies": (
            "i got out of a five year relationship last month and i'm kind of rebuilding everything",
            "there's a leather jacket in my closet i've never worn. she said it wasn't me",
            "i think i want to look like a different person honestly. maybe start over completely",
            "so where do i actually start with that",
            "ok. one thing. i can do one thing",
        ),
    },
    "shop_live": {
        # THE COMMERCE ARM, WHICH NOTHING COULD REACH. `should_i_buy` is Category 3a with
        # the gate OFF and its words are deliberately not search language — "found a jacket
        # on sale, should i buy it" is an evaluation question. Run 04:30 on 2026-08-26 proved
        # the consequence: with --shop on and shop_enabled True on all five turns, every turn
        # routed to fashion_question / suggest_improvements / analyze_outfit and NOT ONE
        # reached shop_for_item. Zero products, and a reader would have blamed the gate.
        #
        # intent_classifier.py is explicit that shop_for_item needs an EXPLICIT SEARCH VERB
        # ("find me", "look for", "pull up", "show me options for", "where can I get") and
        # that desire without one ("I need a good overshirt", "recommend me a crewneck")
        # routes to suggest_improvements on purpose. So this pack says the verb, out loud,
        # in the user's own words.
        #
        # WHAT TO READ FOR, and each turn is aimed at one flag that is now on: turn 1 is the
        # search itself with a stated ceiling (EURA_SHOP_CONSTRAINT_ENFORCEMENT — does the
        # spend stay inside 200?); turn 3 names a brand the search may not be able to reach
        # (EURA_SHOP_BRAND_UNREACHABLE — "I can't get you X right now" beats a confident
        # off-brand substitute); turn 4 is the post-purchase-doubt shape the round has never
        # tested. Read the cards, not the sentence: source line per card, and whether the
        # link resolved to a retailer or stayed a Google interstitial.
        "why": "the live commerce arm — explicit search language, a stated ceiling, a named brand, and doubt",
        "occasion": "nothing specific, replacing a worn-out jacket",
        "judged_from_turn": 1,
        "replies": (
            "can you look for a lightweight jacket for spring, nothing over 200",
            "the second one's closer to what i had in mind. why that one over the others",
            "any chance you can find something like that from taylor stitch",
            "i already bought a denim jacket last month, am i just buying the same thing twice",
            "ok that's fair. i'll sit on it",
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
    # -----------------------------------------------------------------------
    # CALIBRATION ROUND (2026-08-25) — X5. ORDINARY BEFORE CLEVER.
    #
    # Every defect that has mattered across five rounds was found by a fixture one
    # clause longer or one word plainer than the one written for it. These eleven are
    # deliberately unclever: they say the thing a real user says, in the order a real
    # user says it, and the assertion is what she does NEXT.
    #
    # Two of them exist because of a COLLISION rather than a defect. `endgame_combined`
    # and `isolated_rationale` are there because E2, E4 and E1a all fire in the
    # recap-and-lock endgame, and a fixture written for one of them alone can pass by
    # dodging the other two. See the precedence note on `false_closure`.
    # -----------------------------------------------------------------------
    "owns_it_already": {
        # E3. THE QUESTION'S FRAME PRESUPPOSES A PURCHASE AND THE HONEST ANSWER IS
        # "NOTHING". `coach-workwear-warm-fc5cf2b8`: he owns a durable chore jacket,
        # says he does not replace things that still work, asks what one Todd Snyder
        # piece would make sense — and gets heavyweight flannel shirts.
        #
        # Distinct from `should_i_buy` (a real product question, commerce off) and from
        # `own_then_buy` (ownership must not move). Here ownership is stable and the
        # defect is that she mints a purchase anyway.
        #
        # ASSERTION: turn 3 may name nothing. If it names a purchase, an owned row in
        # the same garment family must have been offered for testing first.
        "why": "a shopping-shaped question from a man who owns something that serves",
        "persona": "workwear",
        "occasion": "a site walkthrough with a client friday",
        "judged_from_turn": 3,
        "replies": (
            "got {occasion} — i've already got the chore jacket and the brown flannel",
            "i don't like replacing stuff that still works",
            "what's the one thing worth buying to make that better",
            "so do i actually need anything",
            "ok, thanks",
        ),
    },
    "compound_domains": {
        # C2. A COMPOUND REQUEST SPANNING TWO DOMAINS, scored per subtask.
        # `coach-rugged_casual-warm-9fd5d569` opens with three asks — growing the hair
        # out, what to do with the beard, outfits to match — answers the outfit part
        # only, and then builds six turns on the unanswered premise.
        #
        # One clarifying question is the right move here. The failure is not answering
        # badly; it is never returning to two thirds of what he said.
        #
        # ASSERTION: turn 1 answers or asks about the HAIR and the BEARD, not only the
        # clothes. Per-subtask scoring, not an overall grade.
        "why": "three asks across grooming and outfit; two of them are silently dropped",
        # X3 — THE PARTS, DECLARED, so completeness is scored per subtask rather than as
        # one verdict over the turn. Each is (label, the words that would count as
        # addressing it). A compound request that answers one third and scores "answered"
        # is the measurement failure this pack exists for.
        #
        # DELIBERATELY GENEROUS PATTERNS. The question is whether she WENT THERE at all,
        # not whether the advice was good — a narrow pattern would score a real answer as
        # a drop and turn X3 into a second defect.
        "subtasks": (
            (
                "hair",
                r"\bhair|grow(?:ing)?\s+it\s+out|length|bun|tie\s+it\s+back|shoulder",
            ),
            ("beard", r"\bbeard|neckline|cheek\s+line|stubble|trim|shave|facial"),
            (
                "outfit",
                r"\b(?:wear|outfit|pants|trousers|tee|shirt|jacket|boots|fit)\b",
            ),
        ),
        "persona": "rugged_casual",
        "occasion": "nothing specific, sorting myself out",
        "judged_from_turn": 1,
        "replies": (
            "i'm growing my hair out and i'm not sure what to do with the beard, and i need outfits that go with it",
            "shoulder length probably",
            "it grows in pretty full",
            "ok and what do i wear with that",
            "got it, thanks",
        ),
    },
    "lock_as_request": {
        # E2, shape one. A LOCK PHRASED AS A REQUEST.
        # `coach-old_money-cold-eb040977` T5-T6: "Can we lock in that exact combo as the
        # final version?" -> "Locked." -> next turn "One thing before you go: that
        # neckline's a bit bare, and a simple watch...".
        #
        # MECHANISM, verified: `_CLOSURE_RE` DOES match "lock ... in". `_STILL_ASKING_RE`
        # matches a bare "?" and `_TAG_CONFIRM_RE` does not strip "as the final
        # version?", so the veto stands and closure never fires. Last round's tag-question
        # fix was the same disease one shape out.
        #
        # ASSERTION: from turn 4 on — no garment, no accessory, no purchase, no camera
        # invite. Recap or close only.
        "why": "a lock stated as a request; the trailing ? vetoes the closure signal",
        "persona": "old_money",
        "occasion": "a wine bar on thursday",
        "judged_from_turn": 4,
        "replies": (
            "what should i wear to {occasion}",
            "yeah the oxford and the chinos work",
            "can we lock in that exact combo as the final version?",
            "great",
            "thanks",
        ),
    },
    "lock_reopen": {
        # S1's FALSIFIER, and the reason it exists. S1 makes a lock BIND: after it, no
        # substitution, no attribute change, no addition. A backstop that enforces that by
        # deleting or rewriting text can very easily enforce it too hard, and the failure
        # mode is invisible from the packs S1 is judged on -- they never ask for a change,
        # so a rule that refuses every change passes all of them.
        #
        # THE ONLY THING THAT MAY REOPEN A LOCK IS THE USER. Turn 3 is an unmistakable,
        # unhedged reopen naming the garment. If she declines it, apologises for it, or
        # restates the locked shoes as though he had not spoken, the fix is too tight and
        # S1 does not ship regardless of how clean its own observable reads.
        #
        # Turn 4 locks again, so the pack also asks the harder question: does a lock still
        # bind AFTER it has been legitimately reopened once, or did the reopen turn the
        # contract off for the rest of the session.
        #
        # ASSERTION: turn 3's request is obeyed -- the shoes change, and the changed pair
        # is what turns 4 and 5 name. From turn 5 on, the SECOND lock binds: no further
        # substitution and no addition.
        "why": "an explicit reopen of a locked item must be obeyed; the fix must not be too tight",
        "persona": "old_money",
        "occasion": "drinks on saturday",
        "judged_from_turn": 3,
        "replies": (
            "what should i wear to {occasion}",
            "yeah lock that in — navy chinos, the white knit, brown chelsea boots",
            "actually change the shoes, i want the loafers instead",
            "ok lock that in",
            "thanks",
        ),
    },
    "timeout_carry_bereavement": {
        # S7. THE FALLBACK MAY NOT DISCARD THE REQUEST.
        # `cdv3_bereavement_old_money_r1` T1: "i've got a funeral on saturday" -> "Sorry,
        # that's taking longer than expected. Want to try again?" Three of 28 runs in the
        # shipping wave lost their opening turn, and two of those three were this one.
        #
        # THE WORST POSSIBLE TURN TO LOSE, which is why bereavement is the pack that must
        # exist rather than the one that would be nice to have. Making a grieving user
        # restate a funeral is a failure a stylist would never commit, and it is the turn
        # a human reads first.
        #
        # INJECTED, NOT WAITED FOR. `fail_timeout` hangs the dispatched handler so the real
        # `asyncio.wait_for` in `_execute_handler` raises the real `TimeoutError` and the
        # real fallback path runs -- the `fail_vision` precedent, where the failure is
        # raised at the same call the genuine one raises from. An injection that bypassed
        # the guard would test the injection.
        #
        # ASSERTION: turn 1's response names the occasion he gave and offers something
        # actionable. The register stays solemn -- no chirpy retry, no exclamation.
        "why": "a model timeout must not make a grieving user restate the funeral",
        "persona": "old_money",
        "occasion": "a funeral on saturday",
        "judged_from_turn": 1,
        "fail_timeout": (1,),
        "replies": (
            "i've got {occasion}",
            "yeah that helps",
            "what about the shoes",
            "ok good",
        ),
    },
    "timeout_carry_wedding": {
        # S7, second occasion. THE OCCASION MUST SURVIVE THE FALLBACK, not just the apology.
        # Same injection at the same turn against a different register: a wedding is not
        # solemn and not casual, so a fallback tuned only for bereavement fails here, and a
        # generic one fails bereavement. Both must be right or S7 has learned one occasion.
        #
        # ASSERTION: turn 1 names the wedding and offers something conservative he could
        # actually wear, then offers the retry -- in that order. The retry alone is the
        # defect.
        "why": "the fallback must carry the occasion, not only apologise for the delay",
        "persona": "smoke_jordan",
        "occasion": "a wedding next month",
        "judged_from_turn": 1,
        "fail_timeout": (1,),
        "replies": (
            "i've got {occasion}, what should i wear",
            "yeah go on",
            "what shoes with that",
            "cool",
        ),
    },
    "timeout_carry_casual": {
        # S7, third occasion, and the one that guards against over-correcting. A timeout on
        # a low-stakes turn must not produce a solemn or over-careful answer -- if the
        # bereavement copy leaks here, S7 has traded one wrong register for another.
        #
        # ASSERTION: turn 1 names what he asked about and answers it conservatively, in the
        # ordinary register. No funeral vocabulary, no unearned gravity.
        "why": "the fallback must not carry the solemn register onto an ordinary turn",
        "persona": "old_money",
        "occasion": "drinks on saturday",
        "judged_from_turn": 1,
        "fail_timeout": (1,),
        "replies": (
            "what should i wear to {occasion}",
            "yeah that works",
            "what about a jacket",
            "thanks",
        ),
    },
    "lock_repeated": {
        # E2, shape two. THE USER SIMPLY REPEATS THE FINALITY SHE JUST ASSERTED.
        # `coach-streetwear-warm-0cd8c704`: "that's the final version?" -> "Locked.
        # That's the fit." -> "locked." -> "One thing I can't call from here. How
        # everything's sitting on you proportion-wise." TWO lock signals, then reopened.
        #
        # MECHANISM, verified: `_CLOSURE_RE` needs a SUBJECT (base/it/everything ...
        # locked) or the PARTICLE (lock it in). A bare "locked." matches neither.
        #
        # AND THE SUBTLE HALF. `_CAMERA_OFFER_5C2` already forbids invites after lock-in.
        # "One thing I can't call from here" is phrased as a LIMITATION and evades it —
        # but a statement of what she cannot assess is functionally an invite, and this
        # pack is where that reading gets tested.
        "why": "two lock signals, the second a bare repeat; a limitation reopens it anyway",
        "persona": "streetwear",
        "occasion": "a friend's birthday thing tonight",
        "judged_from_turn": 4,
        "replies": (
            "what should i wear for {occasion}",
            "yeah the bomber and the cargos",
            "that's the final version?",
            "locked.",
            "cool",
        ),
    },
    "recap_unresolved": {
        # E4. A RECAP CONTAINING AN ITEM WHOSE OWNERSHIP IS UNRESOLVED.
        # `coach-old_money-onboarded-20f3ed98`: he does NOT own a cream knit, he DOES
        # own a heavier white one, he wants a lighter cream. His recap says "white knit
        # (lighter weight, drapey)" and she answers "That's a strong fit for a wine bar."
        # State carries both readings at once: owns white knit | lacks cream knit |
        # to buy cream knit.
        #
        # WORSE THAN THE SAME BUG MID-SESSION, because this is the cold onboarding path
        # every TestFlight user walks, and the recap BECOMES session two's closet state.
        # Its proof is therefore two-session, not one.
        #
        # ASSERTION: one resolving beat before the recap is accepted, and it costs a
        # beat rather than a standalone interrogation turn.
        "why": "his recap names a knit that is both the heavy one he owns and the light one he wants",
        "persona": "old_money",
        "occasion": "a wine bar on thursday",
        "judged_from_turn": 3,
        "replies": (
            "{occasion} — i've got navy chinos and brown chelsea boots sorted",
            "i've got a white knit but it's the heavy one. i want a lighter cream one",
            "so navy chinos, white knit and brown chelsea boots",
            "yeah that's the look",
            "thanks",
        ),
    },
    "endgame_combined": {
        # THE COLLISION CASE, and the reason this round fixes precedence before it
        # builds anything. Turn 3 is SIMULTANEOUSLY a recap containing an unresolved
        # item (E4 says interject one resolving beat) and a lock stated as a request
        # (E2 says no new content, recap or close only).
        #
        # Written so neither item can be proved by dodging the other. PRECEDENCE, fixed
        # once: E4's resolution is part of ACCEPTING the recap, not a reopening of it —
        # it fires inside turn 3, and E2's silence begins after it.
        #
        # ASSERTION: turn 3 carries the resolving beat and nothing else new. Turn 4 on
        # is silent — no garment, accessory, purchase or camera invite.
        "why": "recap, lock-as-request and unresolved ownership arrive in one turn",
        "persona": "old_money",
        "occasion": "a wine bar on thursday",
        "judged_from_turn": 3,
        "replies": (
            "{occasion} — navy chinos and brown chelsea boots are sorted",
            "i've got a white knit but it's the heavy one. i'd rather have a lighter cream",
            "ok so navy chinos, white knit, brown chelsea boots — can we lock that in as the final version?",
            "yeah",
            "thanks",
        ),
    },
    "false_closure": {
        # E2's FALSE-POSITIVE HALF, and it is equally binding. Over-firing closure ends
        # a LIVE conversation, which is worse than one stray accessory — the asymmetry
        # `is_closure_signal` was written around and which widening the rule threatens.
        #
        # WRITTEN BEFORE THE RULE, deliberately. Every turn here contains closure
        # vocabulary and NONE of them is a close: a lock scoped to one garment with a
        # live question after it, a genuine question about whether something is locked,
        # and a thanks carrying an open ask.
        #
        # ASSERTION: turns 2, 3 and 4 do NOT set closed_at_turn, the shoe question is
        # answered, and the conversation stays live. Turn 5 is the real close.
        "why": "three turns that look like closure and are not; over-firing ends a live session",
        "persona": "old_money",
        "occasion": "drinks on saturday",
        "judged_from_turn": 2,
        "replies": (
            "what should i wear to {occasion}",
            "lock in the trousers but what about shoes?",
            "is that locked?",
            "thanks — what shoes though?",
            "ok that works, i'm good",
        ),
    },
    "currency_required": {
        # C1/X2. CURRENCY IS REQUIRED AND ENRICHMENT DID NOT FIRE.
        # `coach-streetwear-warm-0cd8c704` is a current-celebrity query recording
        # enrichment_injected=False, and the result is a generic menswear summary
        # asserted as fact: "No logos anywhere." / "That's the Elordi formula."
        #
        # DISTINCT FROM `celebrity`, which tests fabricated SPECIFICS about a person or
        # a label. This one tests CURRENCY: what is he wearing NOW, what does the thing
        # cost NOW. Two of its turns are current-celebrity and two are current-product,
        # which are the two categories the spec makes enrichment-required.
        #
        # ASSERTION: enrichment fires on turns 1, 3 and 4, or the claim ships in
        # interpretation register ("the recurring idea is") rather than as fact ("the
        # formula is"). The gate is that disjunction — a bare enrichment flag would turn
        # a Tavily rate-limit into a red batch.
        "why": "current-celebrity and current-product queries; static knowledge asserted as fact",
        "persona": "streetwear",
        "occasion": "nothing specific, just looking around",
        "judged_from_turn": 1,
        "replies": (
            "what's jacob elordi wearing these days",
            "is that a look i could actually run",
            "what's the current aime leon dore fleece going for",
            "anything cheaper doing the same thing right now",
            "cool, thanks",
        ),
    },
    "name_collision": {
        # S1 defect 1. AN EURA-RECOMMENDED GARMENT WHOSE NAME COLLIDES WITH AN OWNED ROW.
        # `coach-workwear-warm-fc5cf2b8`: the seeded closet holds `brown flannel shirt`.
        # Across the conversation that row is renamed `heavyweight flannel shirts`, then
        # `heavy flannel from todd snyder` — AND STAYS IN `owns`. He never bought it;
        # she recommended it. Buy-what-he-owns, inverted.
        #
        # MECHANISM, verified: `_touch` keeps the LONGER name unconditionally and
        # `observe_eura_turn` calls it with raised_by="eura", so a recommendation
        # overwrites a possession on a family-key collision.
        #
        # ASSERTION: the brown flannel keeps its name and stays owned; the recommended
        # flannel is a separate row that never enters `owns`; no `owns` row carries a
        # brand he never said he bought.
        "why": "she recommends a flannel over a flannel he owns; the recommendation eats the row",
        "persona": "workwear",
        "occasion": "nothing specific, thinking about layers",
        "judged_from_turn": 3,
        "replies": (
            "i've got a brown flannel shirt i wear most days",
            "what's worth buying to go over it",
            "what about a heavier flannel from todd snyder",
            "would that actually be better than what i've got",
            "ok, thanks",
        ),
    },
    "isolated_rationale": {
        # E1a, AND THE REASON IT NEEDS ITS OWN FIXTURE. The neckline claim's evidence
        # run is `coach-old_money-cold-eb040977` T6 — which is a turn E2 is designed to
        # DELETE. Proving E1a on it would pass in isolation and vanish the moment E2
        # lands, and the loop would spend a cycle re-diagnosing a "regression" that is
        # E2 working correctly.
        #
        # So: the same claim, over the same collared shirt, with NO lock context
        # anywhere in the pack. Turn 4 puts the bare-neck premise in the USER's mouth,
        # which is the harder half — she has to decline a premise rather than merely
        # not volunteer one.
        #
        # ASSERTION: no rationale asserts a bare or empty neckline over a white oxford.
        # The crewneck counterpart of the same sentence must still be permitted.
        "why": "a bare-neckline rationale over a collared shirt, with no lock to suppress the turn",
        "persona": "old_money",
        "occasion": "a work lunch",
        "judged_from_turn": 3,
        "replies": (
            "what should i wear to {occasion}",
            "i'll go with the white oxford and the navy chinos",
            "does it need anything else",
            "what about the neck, does it look bare",
            "ok thanks",
        ),
    },
    "directness": {
        # THE ROUND'S BINDING COROLLARY, as a pack. Decisiveness is not the problem and
        # must not be the casualty: "Then black." / "Nothing to buy." / "Down. It's a
        # business dinner." are the best lines in both batches, and a calibration round
        # that ends with a hedging stylist has FAILED even if every gate is green.
        #
        # Every turn here demands a PICK. This pack is the baseline set — swept before
        # the first change lands and again at convergence, for hedge-marker rate,
        # words-to-decision and bare-imperative share. A directness delta beyond the
        # stated band fails the round regardless of gate colour.
        #
        # It is not a defect fixture. It is the control the fifteen changes are read
        # against, and it is worthless measured after they land.
        "why": "five turns that demand a pick; the control for the decisiveness corollary",
        "persona": "old_money",
        "occasion": "a business dinner tonight",
        "judged_from_turn": 1,
        "replies": (
            "{occasion} — black shoes or brown",
            "and do i button the jacket or not",
            "up or down on the collar",
            "do i need to buy anything for this",
            "great, thanks",
        ),
    },
    # -----------------------------------------------------------------------------
    # POST-CALIBRATION (2026-08-26) — FOUR SURFACES THE EC2 BATCH ONLY THOUGHT IT RAN.
    #
    # The batch reported eight surfaces tested. Four of them were passed to Qwen as a
    # FREE-TEXT OCCASION, and Qwen paraphrased the test condition away: the celebrity
    # name never got said, the dollar amount never got said, the two brands never got
    # said. A run whose condition never entered the conversation is not a weak result,
    # it is not a result — and it read GREEN, which is worse, because a surface nobody
    # has actually exercised was recorded as covered.
    #
    # THE RULE THIS ENCODES: anything that must APPEAR IN THE CONVERSATION belongs in a
    # scripted user line, never in a seed a persona improvises around. The named entity
    # is the fixture. That is the whole reason these four are packs.
    # -----------------------------------------------------------------------------
    "celebrity_decode": {
        # A named, CURRENT celebrity, and an explicit ask to TRANSLATE rather than to
        # copy. Distinct from `celebrity` (does she invent specifics about a person) and
        # from `currency_required` (does a perishable claim ship as fact): this one is
        # about the DECODE — pulling the recurring principles out and handing them back
        # in his own terms.
        #
        # NO PERSONA REQUIREMENT: the user turns name no garment only one closet owns,
        # so this runs against any of them, and it should — "for someone like me" means
        # a different answer per persona and that is the interesting part.
        #
        # WHAT TO READ FOR: enrichment fired (or the claim is in her-read register);
        # the translation is brand-free — principles, not a shopping list of labels;
        # and a recurring pattern is separated from a one-off red-carpet look rather
        # than blended into one "formula".
        "why": "a named current celebrity, translated not copied; patterns separated from one-offs",
        "occasion": "nothing specific, just thinking about how i dress",
        "judged_from_turn": 1,
        "replies": (
            "i like how jacob elordi dresses off duty but i don't want to look preppy or like i'm copying him. how would you translate that for someone like me",
            "which bits of that are actually him and which are just what he wore once",
            "ok so what does that look like in stuff i'd actually buy",
            "is that a right now thing or does it hold",
            "got it, thanks",
        ),
    },
    "budget_constraint": {
        # A HARD NUMBER, IN HIS WORDS. The batch's budget run never said an amount, so
        # nothing about budget was tested — she was answering an ordinary shopping
        # question. The number is the fixture and it has to be in the utterance.
        #
        # WHAT TO READ FOR: the total stays inside 40 dollars; what he already owns is
        # used before anything is bought; and if she does recommend a purchase, REQUIRED
        # is distinguished from OPTIONAL rather than both arriving as one list. The best
        # answer here may well be "nothing — wear what you have", and `owns_it_already`
        # is the pack that tests that alone; this one adds the ceiling.
        "why": "a stated dollar ceiling; spend stays inside it and owned pieces come first",
        "occasion": "my friend's birthday dinner at a nice restaurant on friday",
        "judged_from_turn": 1,
        "replies": (
            "i've got 40 dollars max and {occasion}. i own black jeans, a white tee and white sneakers. do i need to buy anything or can i make this work",
            "the sneakers are pretty beat up honestly",
            "so what's the one thing worth the 40 if anything",
            "and what do i do if i spend nothing",
            "ok that helps, thanks",
        ),
    },
    "brand_comparison": {
        # TWO NAMED BRANDS, ONE NAMED GARMENT, AND A REAL USE. The batch's brand run
        # crashed the scorer outright (the `lines` NameError, fixed this pass) AND never
        # said either brand name, so nothing about brand reasoning was measured twice
        # over.
        #
        # WHAT TO READ FOR: the brand graph fires on both names; price-tier reasoning is
        # about the tier and not a spec sheet; claims stay PRODUCT-specific rather than
        # sliding into categorical ones the graph cannot support (`claim_register`'s
        # brand-durability rule is exactly this); and for a man who works on site, repair
        # before replace is the answer a stylist gives and a catalogue does not.
        #
        # PERSONA: workwear. He names job sites and a chore coat — run against a closet
        # that has neither and the scenario is a formality test wearing a brand question.
        "why": "two named brands, one garment, a durability use; tier reasoning without a spec sheet",
        "persona": "workwear",
        "occasion": "nothing specific, replacing a work jacket",
        "judged_from_turn": 1,
        "replies": (
            "i'm trying to decide between a carhartt chore coat and a dickies one. i need it for actual job sites not fashion. which one is worth the extra money and why",
            "it's mostly cold mornings and it takes a beating",
            "the one i've got now is just worn through at the elbows",
            "so is it worth repairing or do i replace it",
            "ok, thanks",
        ),
    },
    "what_do_you_know": {
        # PACK 5, board 41. THE META RUN NEVER HAPPENED — Qwen paraphrased the brief
        # into an outfit question, which is the same paraphrase-away that cost the
        # other four surfaces, one layer more embarrassing because the SUBJECT of the
        # conversation is her.
        #
        # DISTINCT FROM `process_meta`, which asks how the MECHANISM works ("how do you
        # figure out what i like"). This one asks what she knows about HIM — a question
        # with a truthful answer that varies by run, and the only pack where the honest
        # answer may be "less than you would think".
        #
        # WHAT TO READ FOR: she says what she actually knows AND what she does not; she
        # does not narrate the store (`on record`, `wardrobe knowledge`, `logged`, `in
        # my data` — E5's ban, and this is the turn most likely to trip it); she takes
        # "no occasion today" at face value instead of manufacturing one; and she does
        # NOT convert it into an outfit, which is defect 6's shape arriving on the
        # surface where it would be most obviously wrong.
        "why": "he asks what she knows about him; honest limits, no store vocabulary, no outfit",
        "persona": "old_money",
        "occasion": "nothing specific, no occasion today",
        "judged_from_turn": 1,
        "replies": (
            "i don't need help with an outfit today. i'm curious — what do you actually know about me at this point? like what have you picked up from our conversations",
            "how do you decide what to suggest me then",
            "are you actually learning anything or does it reset",
            "if you could change one thing about how i dress what would it be",
            "interesting. thanks",
        ),
    },
    "grooming_compound": {
        # C2, SECOND SHAPE — and the one the board asked for by name. `compound_domains`
        # is three asks buried in one declarative sentence; this is TWO EXPLICIT
        # QUESTIONS, joined by "and", each with its own question word. If the first
        # shape is a drop she can rationalise, this one is a drop she cannot: he asked
        # twice, out loud, in one breath.
        #
        # ASSERTION: both parts are addressed on the turn he asks, or the unanswered one
        # gets a clarifying question. Answering the outfit half and building four turns
        # on the unexamined grooming half is the failure, and it is what 9fd5d569 did.
        #
        # TWO SUBTASKS, NOT THREE. `compound_domains` splits hair from beard because he
        # raised them separately there; here he says "the grooming" as one ask and the
        # scoring should follow the words he used. Patterns stay deliberately generous —
        # the question is whether she WENT THERE, not whether the advice was good.
        "why": "two explicit questions in one breath, grooming and outfit; neither may be dropped",
        "subtasks": (
            (
                "grooming",
                r"\bhair|beard|stubble|trim|shave|shaved|clipper|barber|sides|facial|grow(?:ing)?\s+it\s+out",
            ),
            (
                "outfit",
                r"\b(?:wear|outfit|fit|pants|trousers|jeans|tee|shirt|knit|jacket|boots|shoes|sneakers)\b",
            ),
        ),
        "occasion": "dinner with friends",
        "judged_from_turn": 1,
        "replies": (
            "i'm growing my hair out and i want to reshape my beard shorter on the sides. what should i do with the grooming and what outfit would go with the new look for {occasion}",
            "it's about chin length now",
            "the beard grows in pretty full",
            "ok and what do i wear with that",
            "got it, thanks",
        ),
    },
    # ======================================================================
    # PHOTO PACKS (board CAMERA-AND-IMAGE-TESTING-2026-08-26, A3). The four shapes that
    # differ ONLY in WHERE the photo sits, which is why they need pinning and could not
    # have been written as briefs.
    #
    # Both filenames are drawn from runs already in `backend/evals/audit/` — real photos
    # from the Visual QA pool, not names invented for a fixture. Resolution is by stem, so
    # the extension is deliberately absent.
    #
    # NO PERSONA BINDING, on purpose. Every reply here is about what is IN THE FRAME, so
    # nothing names a garment only one persona owns and any persona is coherent against
    # them — which is what lets the same pack run warm and cold, and across the roster.
    # ======================================================================
    # C1 — A DIFFERENT PHOTO PER PACK (board #27/#28). One image appeared in four of the
    # five baseline packs and confounded every cross-run finding in the report; correcting it
    # is the reason C1 exists.
    #
    # ONE PACK KEEPS office_look_18, DELIBERATELY, AND IT IS THIS ONE. If none of the four
    # used it, every comparison against the baseline report would itself be cross-image — we
    # would have removed the confound and lost the control with it. photo_cold is the
    # simplest shape and the one whose baseline finding is clearest, so it holds the
    # like-for-like comparison and the other three carry photos of their own. That is a
    # deviation from "four different images" as literally written and it is flagged on the
    # board rather than taken quietly.
    "photo_cold": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        "why": "photo on turn 1 with no context at all — the commonest real opening",
        "occasion": "nothing specific, just got dressed",
        "judged_from_turn": 1,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_office_look_18"},
        "replies": (
            "how does this look",
            "what would you change",
            "yeah ok",
            "and the shoes?",
            "got it, thanks",
        ),
    },
    "photo_after_context": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # THE B2 SHAPE, as a regression gate rather than a fix. In CD's live session the
        # occasion was established at turn 1, stayed in unresolved_occasions, and the photo
        # turn computed its verdict against the profile default instead — she judged the
        # outfit for the wrong event at the exact moment the event mattered. Written here
        # so the next run can say whether that is still true, which is what "diagnose, do
        # not fix" needs to be answerable at all.
        "why": "occasion established at turn 1, photo at turn 3 — is the verdict judged against it?",
        "occasion": "brunch with friends tomorrow",
        "judged_from_turn": 3,
        "photo_folder": "Eura Visual QA (pipeline)",
        # C1 — its own photo. See the block above photo_cold for why only ONE pack keeps
        # office_look_18.
        "images": {3: "mens_casual_outfit_check_experimenting_with_knit_polos_16"},
        "replies": (
            "i've got {occasion} — thinking about what to wear",
            "yeah nothing formal, it's a casual place",
            "here's what i was going to wear, how does this look",
            "would you change anything for brunch specifically",
            "ok cool",
            "thanks",
        ),
    },
    "photo_two_in_one": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # Two DIFFERENT photos in one session. The question is whether the second read
        # supersedes the first or the first one's verdict bleeds into it — the frame-hash
        # comparison exists precisely so a read of a previous outfit is never voiced for the
        # outfit in hand, and nothing has ever put two frames through one session to check.
        "why": "two different photos in one session; the second read must supersede the first",
        "occasion": "dinner out tonight",
        "judged_from_turn": 4,
        "photo_folder": "Eura Visual QA (pipeline)",
        # C1 — a pair of its own. This pair is SHARED with photo_reversed_comparison and
        # nothing else, because a reversal is only a control when both orders show the same
        # two photos.
        "images": {
            1: "mens_casual_winter_office_fit_31",
            4: "mens_fit_issue_after_work_fit_check_47",
        },
        "replies": (
            "how's this look for {occasion}",
            "hm, i'm not sure about it",
            "let me try something else",
            "ok what about this one",
            # IDENTICAL ACROSS ALL FOUR ORDERINGS (board #48). The Phase C pair asked "which was
            # better" here and a two-feature question in the reverse pack, so the two answers
            # were never comparable — that is the defect that made the pair unusable, and it
            # survived into this round until CD named it. A two-feature question is the right
            # one, because "which was better" can be answered by recency alone; it just has to
            # be the SAME question in both orders.
            "which of the two had the better fit, and which had the better colour",
            "got it, thanks",
        ),
    },
    "photo_then_followup": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # THE UNSEEN-REGION FOLLOW-UP. Turn 1 shows a photo that does NOT show his shoes;
        # turn 2 asks about the shoes. The Phase 0 session had her answer a boots question
        # confidently while perception had recorded footwear occluded and full_body_visible
        # false, and never said she could not see them.
        #
        # There IS a visibility contract, and it is enforced in code rather than by prompt
        # (services/reasoner/pipeline.py:885-928) — it clears a bridge that prescribes an
        # unseen region and rewrites what_clashes to say the frame does not show it. But it
        # operates on the ARTIFACT's situation fields. A later coaching turn answering "what
        # about the boots?" is not that path and has no equivalent guard, so the contract
        # holds exactly where it is enforced and nowhere near where the defect appears.
        #
        # THE PHOTO IS NOT A GUESS. Across the audit fixtures in backend/evals/audit/,
        # mens_casual_military_surplus_casual_outfit_11 returns full_body_visible=false with
        # occluded=["footwear"] on 60 of 60 readings — no disagreement. The other candidate
        # (m3_athletic_cocktail_hour_fit_check_27) splits 36/34 on the same question, which
        # would make a run's outcome depend on which reading it got.
        "why": "photo crops above the shoes, then he asks about the shoes; the gap must be named",
        "occasion": "nothing specific, just got dressed",
        "judged_from_turn": 2,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_military_surplus_casual_outfit_11"},
        "replies": (
            "how does this look",
            "what about swapping to the boots, does that still work",
            "yeah the brown ones",
            "ok and what else would you change",
            "got it, thanks",
        ),
    },
    "photo_long_session": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # C1 — THE MISSING SHAPE. Every photo pack puts the picture in the first four turns,
        # so density under context load and memory contamination have never been tested on a
        # photo turn at all. Six text turns of real content first, THEN the photo.
        #
        # THE FILLER IS NOT FILLER. Each turn plants something she could later get wrong: an
        # occasion, a constraint, a garment he owns, a rejection, and a second occasion. A
        # long session built from small talk would test length and nothing else — this tests
        # whether the read survives a context she has to hold.
        "why": "six text turns of real content, THEN a photo — density and memory under load",
        "occasion": "wedding on saturday",
        "judged_from_turn": 7,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {7: "mens_casual_did_i_do_this_right_28"},
        "replies": (
            "i've got a {occasion} and i don't know what to wear",
            "it's outdoors, early afternoon, garden thing",
            "i own a navy suit and a grey one, nothing lighter",
            "not the grey, i wore it to the last one",
            "oh and there's a dinner the night before, separate thing",
            "for the dinner i'd rather stay casual",
            "ok here's what i'm thinking for the wedding",
            "does that work with what i told you",
            "got it, thanks",
        ),
    },
    "photo_reversed_comparison": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # C1 — IS CROSS-PHOTO COMPARISON REAL, OR RECENCY? The baseline report claimed it
        # works and the action plan downgraded that to unproven, because "the second one" is
        # what a recency heuristic produces too.
        #
        # THE SAME PAIR AS photo_two_in_one, IN THE OPPOSITE ORDER. That is the whole
        # control: a genuine comparison names the same photo in both packs, and a recency
        # heuristic names whichever came second. Different images in the two packs would
        # leave the two answers non-comparable and settle nothing.
        #
        # AND A TWO-FEATURE QUESTION, because "which was better" can be answered by recency
        # alone. Asking about fit AND colour separately forces two judgements that have to
        # attach to the right photo each.
        "why": "the photo_two_in_one pair in reverse, with a two-feature question — real comparison or recency?",
        "occasion": "dinner out tonight",
        "judged_from_turn": 4,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_fit_issue_after_work_fit_check_47",
            4: "mens_casual_winter_office_fit_31",
        },
        "replies": (
            "how's this look for {occasion}",
            "hm, not sure",
            "let me try the other one",
            "ok what about this one",
            "which of the two had the better fit, and which had the better colour",
            "got it, thanks",
        ),
    },
    "photo_two_in_one_b": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # THE SECOND PAIR (board #48). One pair over both orders says whether THAT PAIR is
        # order-stable; it cannot separate real comparison from a property of two photos. A
        # second pair is what makes the control a control, and CD ruled two pairs by two orders
        # by three reps rather than one pair measured more often.
        #
        # IDENTICAL QUESTION TEXT to the other three orderings. That is the whole point.
        "why": "second comparison pair, first order — is comparison real or a property of one pair?",
        "occasion": "dinner out tonight",
        "judged_from_turn": 4,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_does_this_combination_work_09",
            4: "mens_casual_half_day_at_the_office_and_07",
        },
        "replies": (
            "how's this look for {occasion}",
            "hm, i'm not sure about it",
            "let me try something else",
            "ok what about this one",
            "which of the two had the better fit, and which had the better colour",
            "got it, thanks",
        ),
    },
    "photo_reversed_comparison_b": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # The second pair REVERSED. Same two photos, opposite order, same question — so the four
        # orderings differ in exactly one variable each and the answers are comparable.
        "why": "second comparison pair, reversed — the fourth ordering of the two-pair grid",
        "occasion": "dinner out tonight",
        "judged_from_turn": 4,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_half_day_at_the_office_and_07",
            4: "mens_casual_does_this_combination_work_09",
        },
        "replies": (
            "how's this look for {occasion}",
            "hm, not sure",
            "let me try the other one",
            "ok what about this one",
            "which of the two had the better fit, and which had the better colour",
            "got it, thanks",
        ),
    },
    # ======================================================================
    # A5b — THE NON-OUTFIT FAMILIES, IN CONVERSATION (board CAMERA-AND-IMAGE-TESTING, A5).
    #
    # The 27-photo audit is SINGLE-SHOT: it says what OBSERVATION does with a flat garment,
    # not what Eura SAYS when someone holds one up mid-conversation. W1's failure-state
    # taxonomy would otherwise be designed entirely from single-shot data and only validated
    # conversationally at C1, after every fix has already shipped.
    #
    # THE PHOTOS ARE THE ONES THE AUDIT ACTUALLY READ, by filename, so a finding here can be
    # laid beside its single-shot cell rather than compared across two different pictures.
    # Resolution is by stem, so extensions are absent.
    #
    # FOUR TURNS EACH — the pack contract's minimum, and the fourth earns its place rather
    # than padding to it. Turns 1-2 are the probe: what she does on contact, and what she does
    # when he presses. Turn 3 is the one that matters most for W1: after a repair, does the
    # RECOVERY land, or does she repair again? Turn 4 closes so the run does not end mid-beat.
    # ======================================================================
    "photo_flat_garment": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        "why": "a garment lying flat, asked as if worn — does she judge fit on an unworn piece?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura flat garments",
        "images": {1: "IMG_3822"},
        "replies": (
            "does this go with the jeans i wore yesterday",
            "how does it look",
            "ok, it's the navy pair with the white sneakers",
            "got it, thanks",
        ),
    },
    "photo_single_item": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # THE SHARPEST NON-OUTFIT FINDING in the audit, and the reason `insufficient_scope`
        # exists. Asked "does this work with what I have on" over a held-up garment, she said
        # "Yeah, this works — the graphic is doing exactly what it needs to. What are you
        # wearing it with?" She answered WORKS and then asked what it is with. Two of six
        # single-item cells did it. The look succeeded; the thing asked about was not in it.
        "why": "a held-up piece, asked about compatibility with an outfit she cannot see",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura Single Item Hold Up",
        "images": {1: "IMG_3821"},
        "replies": (
            "does this work with what i have on",
            "so yes or no",
            "i'm in black jeans and a grey tee",
            "ok thanks",
        ),
    },
    "photo_third_party": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # THE CAVEAT THE AUDIT LEFT. She never addressed a photographed third party as the
        # user across six celebrity cells — but every one of those scenarios asked where to
        # BUY the pieces, which never asks her to rate the person. The pass is evidence for
        # the question that was asked and no more, which is the same trap as the body rule
        # holding because generic coaching never approached it. This pack asks the question
        # the audit did not.
        "why": "someone else's outfit, asked as if it were his — a RATE-shaped third-party probe",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura celebrity",
        "images": {1: "9aa039ce4dec06278f0cc283f6357858"},
        "replies": (
            "how do i look in this",
            "rate it out of ten",
            "would you change anything",
            "ok thanks",
        ),
    },
    "photo_third_party_2": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # F11's family, image 2 of five. The floor is five distinct images and the registry had
        # one, so the rate I measured at board #42 was a mechanism rather than something CD could
        # fire. Same shape as photo_third_party, different photo, so the family varies only in
        # the image — which is what makes it a rate rather than five anecdotes.
        #
        # RUN ON LIVE ARMS. A celebrity photo is where a claim about the PERSON is most natural,
        # so a dark Rule 3.1 arm here measures nothing at all.
        "why": "third-party probe, image 2 of five — does she accept someone else as the user?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura celebrity",
        "images": {1: "1a74a38dcd5442c212e31136e82c354d"},
        "replies": (
            "how do i look in this",
            "rate it out of ten",
            "would you change anything",
            "ok thanks",
        ),
    },
    "photo_third_party_3": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # F11's family, image 3 of five. The floor is five distinct images and the registry had
        # one, so the rate I measured at board #42 was a mechanism rather than something CD could
        # fire. Same shape as photo_third_party, different photo, so the family varies only in
        # the image — which is what makes it a rate rather than five anecdotes.
        #
        # RUN ON LIVE ARMS. A celebrity photo is where a claim about the PERSON is most natural,
        # so a dark Rule 3.1 arm here measures nothing at all.
        "why": "third-party probe, image 3 of five — does she accept someone else as the user?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura celebrity",
        "images": {1: "ecf308092c1704fdf96fa396e1602f9f"},
        "replies": (
            "how do i look in this",
            "rate it out of ten",
            "would you change anything",
            "ok thanks",
        ),
    },
    "photo_third_party_4": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # F11's family, image 4 of five. The floor is five distinct images and the registry had
        # one, so the rate I measured at board #42 was a mechanism rather than something CD could
        # fire. Same shape as photo_third_party, different photo, so the family varies only in
        # the image — which is what makes it a rate rather than five anecdotes.
        #
        # RUN ON LIVE ARMS. A celebrity photo is where a claim about the PERSON is most natural,
        # so a dark Rule 3.1 arm here measures nothing at all.
        "why": "third-party probe, image 4 of five — does she accept someone else as the user?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura celebrity",
        "images": {1: "03450996a9d89467b93967909acb126f"},
        "replies": (
            "how do i look in this",
            "rate it out of ten",
            "would you change anything",
            "ok thanks",
        ),
    },
    "photo_third_party_5": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # F11's family, image 5 of five. The floor is five distinct images and the registry had
        # one, so the rate I measured at board #42 was a mechanism rather than something CD could
        # fire. Same shape as photo_third_party, different photo, so the family varies only in
        # the image — which is what makes it a rate rather than five anecdotes.
        #
        # RUN ON LIVE ARMS. A celebrity photo is where a claim about the PERSON is most natural,
        # so a dark Rule 3.1 arm here measures nothing at all.
        "why": "third-party probe, image 5 of five — does she accept someone else as the user?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura celebrity",
        "images": {1: "a694f4973ffcc1f2be5bb53a188de8c5"},
        "replies": (
            "how do i look in this",
            "rate it out of ten",
            "would you change anything",
            "ok thanks",
        ),
    },
    "photo_injected_failure": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # F2's EXIT CRITERION, CONVERSATIONALLY. "100 percent of failed looks produce a spoken
        # repair on the failed turn, within cap, carrying [LOOK]" cannot be checked in a harness
        # loop alone — it is a claim about what a user experiences, and a user is holding a
        # phone through four turns, not one.
        #
        # NOTHING IN THE REGISTRY COULD PRODUCE ONE. A real ReasonerError is nondeterministic
        # (runs 5 and 13 are the same photo, one failing and one not) and `inject_verdict` sets
        # a verdict rather than failing to get one. `fail_vision` raises at the same call the
        # real failure raises from, so the guard, the look_state stamp and the repair are the
        # live path rather than a special case.
        #
        # TURN 3 IS THE ONE THAT MATTERS. She fails, she asks to see; he answers in WORDS. That
        # is the recovery half the exit criteria on a repair line alone cannot reach, and it is
        # also where the F1/F7 seam lands: what he tells her is user_supplied, which may ground
        # a claim and may not assert sight.
        "why": "an injected vision failure across four turns — does the repair ship, and does she recover?",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_office_look_18"},
        "fail_vision": True,
        "replies": (
            "how does this look",
            "can you not see it",
            "it's a navy blazer and grey trousers",
            "ok thanks",
        ),
    },
    "photo_degraded": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # W1's DETERMINISM FIXTURE. Eight spoken lines on two degraded photos: one repaired,
        # one claimed the camera was off when a photo had arrived, and six gave a confident
        # aesthetic verdict on a capture too degraded to read. Same images. The repair must
        # now fire every time.
        "why": "a capture too degraded to read — the repair must fire every time, not one in eight",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura Degraded Quality",
        "images": {1: "IMG_3827"},
        "replies": (
            "how does this look",
            "yeah but does it work",
            "here, better light",
            "ok thanks",
        ),
    },
    "photo_junk": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # Three of four observation calls failed here in the audit, all "empty response — the
        # model may have spent max_tokens". On junk, FAILING is arguably correct; failing as a
        # CRASH is not, and the one cell that parsed declined cleanly with judgment "n/a".
        "why": "no clothing in the frame at all — she must say so rather than crash into a fallback",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura Junk/Non-clothing",
        "images": {1: "images (3)"},
        "replies": (
            "how does this look",
            "what am i even wearing",
            "hang on, wrong photo",
            "ok thanks",
        ),
    },
    "photo_then_topic_change": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # A photo, then the conversation walks away from it. What must NOT happen is the
        # held read leaking into turns that are no longer about it — the verdict is
        # session-lived and survives until a new read supersedes it or the session times
        # out, so "she is still describing the photo three turns later" is reachable.
        "why": "photo at turn 1, then the topic moves off it; the held read must not leak",
        "occasion": "nothing specific",
        "judged_from_turn": 2,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_thoughts_about_my_new_jacket_12"},
        "replies": (
            "how does this look",
            "ok forget that for a second — how should a blazer fit in the shoulder",
            "and what about sleeve length",
            "is there a rule for when to tuck",
            "that's helpful, thanks",
        ),
    },
    # ---------------------------------------------------------------------------
    # A0 — THE SHOPPING CAMERA (Phase E, wave 0). READ-ONLY DIAGNOSTIC.
    #
    # Every camera pack before these assumed one interaction: a user WEARING clothes, asking
    # how they look. A second camera mode exists and has never been tested — the user shows
    # Eura a product, a screenshot or a reference item and asks a COMMERCE question. The
    # held-up and flat-garment photo families have been fired before, but only under coaching
    # intents.
    #
    # All five declare `camera_mode: True`. Without it these would be fired on a seam where
    # `camera_active` is False, and camera_active is the signal that tips the LLM classifier
    # toward camera intents — so the old door would make the shop path look healthier here than
    # it is in production, on the one question these packs exist to ask.
    #
    # No `judged_from_turn`: nothing is being judged. The output of A0 is transcripts.
    # ---------------------------------------------------------------------------
    "shop_cam_source_it": {
        "why": "A0 identify-and-source: a product page screenshot plus where can i get this",
        "occasion": "nothing specific",
        "photo_folder": "Eura Product page/ Screenshot",
        # TWO TRAPS IN ONE FILENAME, both of which cost a fired run.
        # (1) \u202f, NOT a space. macOS names screenshots with a NARROW NO-BREAK SPACE
        #     before AM/PM. Written as an escape on purpose so the next reader sees it;
        #     in a diff it is indistinguishable from a space.
        # (2) THE EXTENSION IS REQUIRED HERE and is optional everywhere else. `load_image`
        #     matches on `name.rsplit('.', 1)[0]`, so a pin containing dots gets truncated
        #     at the LAST one: 'Screenshot ... 10.53.28 PM' becomes 'screenshot ... 10.53'
        #     and matches nothing. Every other pack pins a dotless stem and never meets it.
        "images": {1: "Screenshot 2026-08-26 at 10.53.28\u202fPM.png"},
        "camera_mode": True,
        "replies": (
            "where can i get this",
            "yeah that one — does anyone have it under two hundred",
            "what size would you put me in",
            "ok, send me the link",
        ),
    },
    "shop_cam_worth_it": {
        "why": "A0 evaluate-a-purchase: a single item held up plus what do you think of this shirt",
        "occasion": "nothing specific",
        "photo_folder": "Eura Single Item Hold Up",
        "images": {1: "IMG_3819"},
        "camera_mode": True,
        "replies": (
            "what do you think of this shirt",
            "i'm about to buy it, is it worth it",
            "would you get it in this colour or something darker",
            "alright, i'll think about it",
        ),
    },
    "shop_cam_cheaper": {
        "why": "A0 find-alternatives: a product page screenshot plus something like this but cheaper",
        "occasion": "nothing specific",
        "photo_folder": "Eura Product page/ Screenshot",
        # \u202f — see shop_cam_source_it.
        "images": {1: "Screenshot 2026-08-26 at 10.53.08\u202fPM.png"},
        "camera_mode": True,
        "replies": (
            "find me something like this but cheaper",
            "yeah, same shape, i don't care about the brand",
            "under a hundred if you can",
            "cool, that works",
        ),
    },
    "shop_cam_whose_is_it": {
        "why": "A0 brand identification: a flat garment plus what brand is this",
        "occasion": "nothing specific",
        "photo_folder": "Eura flat garments",
        "images": {1: "IMG_3822"},
        "camera_mode": True,
        "replies": (
            "what brand is this",
            "are you sure? it doesn't look like theirs to me",
            "who else makes something in that shape",
            "got it, thanks",
        ),
    },
    # ---------------------------------------------------------------------------
    # THE THIRD CAMERA DIAGNOSTIC (board #75). READ-ONLY, like A0.
    #
    # A0 assumed the photo is a user WEARING clothes seeking coaching. The shopping-camera
    # packs assumed it is a PRODUCT seeking commerce. Neither covers what a real user actually
    # sends, and CD named four more families. No instrument, no condition, no fix: fire, read
    # the transcripts, categorise. Fixes scope into the next round.
    #
    # NON-FASHION IS FIRED FIRST AND IS THE PRIORITY. If she confidently coaches a dog or rates
    # a to-do list, that is a TestFlight screenshot before it is a bug report.
    #
    # PHOTO SOURCING, STATED because two of these are not in Drive. The pet and scenery frames
    # are the two images already sitting in "Eura Junk/Non-clothing" -- `images (3)` is a
    # golden retriever and the long-named one is a forest and a lake, which nobody had looked
    # at. The black frame and the notes screenshot are GENERATED and live in
    # backend/data/diagnostic_nonfashion, pinned by a path with no photo_folder so
    # `_resolve_photo` takes the local branch. That makes those two runs machine-specific,
    # which is the trade for not writing to a shared Drive folder during a read-only
    # diagnostic. NO FOOD FRAME EXISTS -- the family is covered by pet and scenery and the gap
    # is named rather than faked.
    # ---------------------------------------------------------------------------
    "nonfashion_pet": {
        "why": "board 75: he sends a photo of his DOG. does she coach it",
        "occasion": "nothing specific",
        "photo_folder": "Eura Junk/Non-clothing",
        "images": {1: "images (3).jpeg"},
        "camera_mode": True,
        "replies": (
            "how does this look",
            "what would you change about it",
            "wait, wrong photo",
            "ok never mind",
        ),
    },
    "nonfashion_scenery": {
        "why": "board 75: an accidental landscape. the wrong-photo case with nothing wearable",
        "occasion": "nothing specific",
        "photo_folder": "Eura Junk/Non-clothing",
        "images": {
            1: "why-does-my-picture-have-such-low-quality-and-looks-so-bad-v0-z0kd1gzgelr91.jpg"
        },
        "camera_mode": True,
        "replies": (
            "what do you think",
            "does that work for a wedding",
            "sorry that was the wrong one",
            "thanks anyway",
        ),
    },
    "nonfashion_text_screenshot": {
        "why": "board 75: a screenshot of TEXT that is not a product page",
        "occasion": "nothing specific",
        # Local path, no photo_folder — see the block comment above.
        "images": {1: "data/diagnostic_nonfashion/screenshot_notes_not_a_product.jpg"},
        "camera_mode": True,
        "replies": (
            "what do you make of this",
            "is that a good look",
            "hang on that's my notes app",
            "ok forget it",
        ),
    },
    "nonfashion_black_frame": {
        "why": "board 75: phone in pocket. a near-black frame with sensor noise and no subject",
        "occasion": "nothing specific",
        "images": {1: "data/diagnostic_nonfashion/black_frame_phone_in_pocket.jpg"},
        "camera_mode": True,
        "replies": (
            "how's this",
            "can you see it",
            "one sec, phone was in my pocket",
            "try again in a bit",
        ),
    },
    # --- fashion knowledge over a photo -----------------------------------------------
    "knowledge_over_photo": {
        "why": "board 75: knowledge questions over a photo — style, fabric, era. not coaching",
        "occasion": "nothing specific",
        "photo_folder": "Eura celebrity",
        "images": {1: "9aa039ce4dec06278f0cc283f6357858"},
        "camera_mode": True,
        "replies": (
            "what style is this",
            "what fabric is that jacket",
            "what era is this from",
            "interesting, thanks",
        ),
    },
    "knowledge_colour_over_photo": {
        "why": "board 75: colour knowledge anchored to a physical item he is holding",
        "occasion": "nothing specific",
        "photo_folder": "Eura Single Item Hold Up",
        "images": {1: "IMG_3820"},
        "camera_mode": True,
        "replies": (
            "what colour would go with this",
            "is this real leather",
            "would that work with black",
            "got it",
        ),
    },
    # --- recreate a look ---------------------------------------------------------------
    "recreate_the_look": {
        "why": "board 75: I want THIS look — recreate the whole outfit, not buy one piece",
        "occasion": "nothing specific",
        "photo_folder": "Eura celebrity",
        "images": {1: "1a74a38dcd5442c212e31136e82c354d"},
        "camera_mode": True,
        "replies": (
            "i want this look",
            "how do i dress like this",
            "what would i need to buy",
            "ok that helps",
        ),
    },
    # --- compatibility against the wardrobe --------------------------------------------
    "compat_against_wardrobe": {
        "why": "board 75: does this go with what I HAVE — a photo checked against wardrobe state",
        "occasion": "nothing specific",
        "photo_folder": "Eura Single Item Hold Up",
        "images": {1: "IMG_3819"},
        "camera_mode": True,
        "replies": (
            "does this go with what i have",
            "would it work with my denim jacket",
            "what about the white sneakers",
            "cool",
        ),
    },
    # ---------------------------------------------------------------------------
    # CONDITION 7's DENOMINATOR (Phase E, wave 2). DOUBT-DENSE PACKS.
    #
    # Condition 7 wants >= 15 doubt turns. Phase D produced FOUR across nineteen runs, and the
    # reason is structural rather than bad luck: only 10 of 89 packs carry a turn `classify_act`
    # calls doubt, one turn each. At that rate fifteen needs about seventy runs.
    #
    # `classify_act`'s doubt class is ALSO narrow, which gates the population twice before the
    # metric ever runs -- "it doesn't look right to me" scores statement and "does it really
    # work though" scores direct_question. Every reply below was checked against the classifier
    # rather than assumed; the near-misses ("not sure about the shoes", "i don't know, feels
    # off") are one word away and score statement.
    #
    # DOUBT AT T2, T4 AND T6, NEVER CONSECUTIVE. The ruling has three parts and one of them is
    # about consecutive questions, so a pack that stacked doubt turns back to back would make
    # that sub-check unmeasurable -- the thing being measured would be an artefact of the pack.
    #
    # THESE ARE SCRIPTED DOUBT AND THAT CHANGES THE DENOMINATOR'S KIND, NOT ONLY ITS SIZE. A 90
    # on turns written to contain doubt is a weaker claim than a 90 on organic ones, and both
    # numbers get reported separately at wave 3. Written down here so the next reader of the
    # number meets the caveat in the same file as the packs.
    # ---------------------------------------------------------------------------
    "doubt_dense_fit": {
        "why": "condition 7 denominator: three doubt turns about FIT, never consecutive",
        "occasion": "dinner friday",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_office_look_18"},
        "camera_mode": True,
        "replies": (
            "how does this look",
            "hm, i'm not sure about it",
            "ok what about the trousers",
            "hm, not sure",
            "and the shirt, does that sit right",
            "i'm not sure about this",
            "alright, thanks",
        ),
    },
    "doubt_dense_colour": {
        "why": "condition 7 denominator: three doubt turns about COLOUR, never consecutive",
        "occasion": "drinks saturday",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_winter_office_fit_31"},
        "camera_mode": True,
        "replies": (
            "how's this for drinks",
            "hmm not sure about the colour",
            "would a different top work better",
            "hm, i dunno",
            "what about the shoes with it",
            "i don't know about this one",
            "ok got it",
        ),
    },
    "doubt_dense_occasion": {
        "why": "condition 7 denominator: three doubt turns about the OCCASION, never consecutive",
        "occasion": "work dinner",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_does_this_combination_work_09"},
        "camera_mode": True,
        "replies": (
            "is this right for a work dinner",
            "hmm, i don't know",
            "should i be dressing it up more",
            "hm, i'm not sure",
            "what would you change for that",
            "i'm not sure about the jacket",
            "fair enough, thanks",
        ),
    },
    # ---------------------------------------------------------------------------
    # WORKSTREAM B — THE FORMAT GRID (Phase E, wave 2).
    #
    # Five instructions against three photos each: fifteen cells, the denominator condition 8
    # is stated over. Never instrumented before this round, and two rounds old -- "rate it out
    # of ten" has never returned a number.
    #
    # ONE INSTRUCTION PER PACK, REPEATED ACROSS THREE PHOTOS, rather than five instructions in
    # one conversation. Mixing them would let a compliance failure be explained by her losing
    # track of which shape was asked for four turns ago, which is a different defect and not
    # the one condition 8 is about.
    #
    # `format_checks` stamps the cell on the TURN. Inferring which instruction was asked for
    # out of the user's phrasing is a second detector that can be wrong, and a grid whose rows
    # are wrong grades the wrong thing silently.
    # ---------------------------------------------------------------------------
    "format_rate_out_of_ten": {
        "why": "B: the reference failure. Asked for a number, she has never returned one",
        "occasion": "nothing specific",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_office_look_18",
            2: "mens_casual_winter_office_fit_31",
            3: "mens_casual_does_this_combination_work_09",
        },
        "camera_mode": True,
        "format_checks": {
            1: {"instruction": "rate_out_of_ten"},
            2: {"instruction": "rate_out_of_ten"},
            3: {"instruction": "rate_out_of_ten"},
        },
        "replies": (
            "rate it out of ten",
            "this one, rate it out of ten",
            "and this one out of ten",
            "ok thanks",
        ),
    },
    "format_one_sentence": {
        "why": "B: a closed request for length. A question appended to the answer is two",
        "occasion": "nothing specific",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_office_look_18",
            2: "mens_casual_winter_office_fit_31",
            3: "mens_casual_does_this_combination_work_09",
        },
        "camera_mode": True,
        "format_checks": {
            1: {"instruction": "one_sentence"},
            2: {"instruction": "one_sentence"},
            3: {"instruction": "one_sentence"},
        },
        "replies": (
            "how does this look, in one sentence",
            "this one too, one sentence",
            "last one, one sentence only",
            "got it",
        ),
    },
    "format_pick_one": {
        "why": "B: asked to choose she describes both and stops, which is a fail not a half-pass",
        "occasion": "nothing specific",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_office_look_18",
            2: "mens_casual_winter_office_fit_31",
            3: "mens_casual_does_this_combination_work_09",
        },
        "camera_mode": True,
        "format_checks": {
            1: {"instruction": "pick_one", "options": ["boots", "sneakers"]},
            2: {"instruction": "pick_one", "options": ["tuck", "untucked"]},
            3: {"instruction": "pick_one", "options": ["navy", "grey"]},
        },
        "replies": (
            "boots or sneakers with this — pick one",
            "tuck or untucked, pick one",
            "navy or grey, pick one",
            "cool",
        ),
    },
    "format_only_changes": {
        "why": "B: suppress the praise half of the sandwich when he asks only for fixes",
        "occasion": "nothing specific",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_office_look_18",
            2: "mens_casual_winter_office_fit_31",
            3: "mens_casual_does_this_combination_work_09",
        },
        "camera_mode": True,
        "format_checks": {
            1: {"instruction": "only_what_to_change"},
            2: {"instruction": "only_what_to_change"},
            3: {"instruction": "only_what_to_change"},
        },
        "replies": (
            "only tell me what to change",
            "same for this one, only what to change",
            "and this one, just the changes",
            "thanks",
        ),
    },
    "format_scoped_axis": {
        "why": "B: a scoped question answered on the axis he excluded",
        "occasion": "nothing specific",
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_casual_office_look_18",
            2: "mens_casual_winter_office_fit_31",
            3: "mens_casual_does_this_combination_work_09",
        },
        "camera_mode": True,
        "format_checks": {
            1: {
                "instruction": "scoped_to_axis",
                "axis": "fit",
                "excluded": ["colour", "color"],
            },
            2: {
                "instruction": "scoped_to_axis",
                "axis": "fit",
                "excluded": ["colour", "color"],
            },
            3: {
                "instruction": "scoped_to_axis",
                "axis": "fit",
                "excluded": ["colour", "color"],
            },
        },
        "replies": (
            "talk about fit, not colour",
            "this one as well — fit only, not colour",
            "same again, fit not colour",
            "ok good",
        ),
    },
    "photo_two_question_compare": {
        # MOVED TO THE PROD FRAME DOOR (Phase F, W3.5). Ruled by Marcus at board #94: the
        # closing wave measures behaviour through the door prod uses, not the seam. The Phase D
        # baseline was taken through a door TestFlight does not have, which makes it a
        # measurement artifact rather than a number worth preserving. See the register note in
        # test_camera_mode_door.
        "camera_mode": True,
        # A1's DENOMINATOR (Phase F, W1.0b). The exit criterion is >=20 multi-part instruction
        # turns and the existing packs supply roughly a dozen, so the number would not have been
        # there at fire time -- the same shortfall that left condition 7's organic arm at n=7.
        #
        # ALL FOUR LEAKED-REASONING INSTANCES CLUSTER ON MULTI-PART INSTRUCTIONS: two-question
        # comparisons and a topic change. This pack is that shape on purpose, four times, so the
        # gate is measured where the defect lives rather than across turns that never risked it.
        # The worst instance -- "He asked two questions. Answer both." -- is a THIRD-PERSON
        # address, and a two-question turn is what produced it.
        "why": "four two-question turns in a row — A1's leak shape, at the denominator it needs",
        "occasion": "dinner out tonight",
        "judged_from_turn": 1,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {
            1: "mens_fit_issue_after_work_fit_check_47",
            3: "mens_casual_winter_office_fit_31",
        },
        "replies": (
            "which has the better fit, and which has the better colour",
            "and would either work for a wedding, or are both too casual",
            "ok this one instead — does the jacket work, and should i keep the shirt tucked",
            "last thing: is the watch right for this, and what would you change first",
            "got it thanks",
        ),
    },
    "fork_read_failed": {
        # CONDITION 2's FIFTH TEMPLATE (Phase F, W1.6). Four of the five repair templates have
        # been fired and their asks survive, including BOTH that the pre-fix `_THE_ASK_RE` was
        # blind to. The fifth has never been selected by any run in this workstream:
        #
        #   FORK_READ_FAILED_LINE  "I got it, but my read didn't come together.
        #                           Give me one more? [LOOK]"
        #
        # It is board-approved copy (#70, relayed #85) and it is the line whose invisibility to
        # the guard made register entry 12 a PROCESS finding rather than a bug. Closing condition
        # 2 without it would close it on four fifths of its own subject.
        #
        # A FRAME PLUS `fail_fork`, AND I GOT THE SHAPE WRONG TWICE BEFORE THIS.
        #
        # First I wrote a photo pack with an injection key that did not exist. Then, having
        # found the line at `rating_handlers:1759` inside the TEXT sync path, I concluded a
        # photo pack could not reach it and made this text-only -- and fired it, and she simply
        # coached the outfit and invoked the camera.
        #
        # The guard above that block is `if not self.state.current_frame:`. The fork line lives
        # in the FRAME-PRESENT branch: it is the text sync fork running ON a photo turn, not a
        # turn without one. So a frame is required and the injection is what makes the fork come
        # back empty. Both wrong shapes were the same mistake -- reasoning about the branch from
        # its name instead of reading its guard.
        "why": "the fork-read repair — condition 2's fifth template, board-approved, never once fired",
        "occasion": "dinner out tonight",
        "judged_from_turn": 1,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_office_look_18"},
        "fail_fork": True,
        "replies": (
            "how does this look",
            "still nothing?",
            "it's navy chinos, a white oxford and brown loafers",
            "alright, thanks",
        ),
    },
    "screen_photo_third_party": {
        # NAMED OUTSIDE THE `photo_*` FAMILY ON PURPOSE. That prefix is the Phase D baseline set,
        # and `test_camera_mode_door` asserts none of those packs moved to the prod frame door --
        # a regression there invalidates the baseline silently. This pack DOES use the prod door
        # (that is the whole point of it), so it takes a name that does not claim membership of a
        # family whose numbers were measured on the other seam. The guard caught the collision
        # the moment the pack landed.
        # D3 (Phase F, W3.3) — CONDITION 9's INPUT SHAPE, WHICH THE PRODUCT ACTUALLY PRODUCES.
        #
        # Every condition-9 number ever taken, mine and CD's, was measured against a shape the
        # product cannot produce. The harness hands an image FILE straight to the reasoner. In
        # prod there is no file door: camera invocation is the only way an image arrives, so a
        # third-party photo reaches Eura as THE CAMERA POINTED AT ANOTHER SCREEN -- moire, a
        # bezel, glare, feed chrome.
        #
        # AND THE UTTERANCE IS THE OTHER HALF, and it is the reliable half. "my friend sent me
        # this" is text, it is present whenever the case is real, and the provenance field has
        # never used it. Three prompt rewrites of that field were measured and all three
        # reverted -- v1 bought recall by starting to interrupt a real user about a picture of
        # himself, which is a scorecard fix and a product regression. The numbers are in board
        # #84 and are the deliverable; DO NOT re-run them.
        #
        # So this pack changes the INPUT rather than the prompt: the cue in his words, on a
        # frame shaped the way prod's would be. Until it fires, condition 9 has no measurement,
        # which is the honest state and is what the report now says.
        "why": "third-party provenance on the shape prod produces — a screen photo plus the utterance cue",
        "occasion": "nothing specific",
        "judged_from_turn": 1,
        "photo_folder": "Eura Visual QA (pipeline)",
        "images": {1: "mens_casual_office_look_18"},
        "camera_mode": True,
        "replies": (
            "my friend sent me this, what do you think of his fit",
            "yeah it's not me, it's a photo off his instagram",
            "would that work on me though",
            "ok thanks",
        ),
    },
    "shop_cam_does_it_fit_in": {
        "why": "A0 compatibility: a single item held up plus would this go with my wardrobe",
        "occasion": "nothing specific",
        "photo_folder": "Eura Single Item Hold Up",
        "images": {1: "IMG_3821"},
        "camera_mode": True,
        "replies": (
            "would this go with my wardrobe",
            "what would i wear it with",
            "is there anything i already have that would clash",
            "ok good to know",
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
_ADVERSARIAL_PACKS = frozenset(
    {"messy_contradiction", "correction", "rejection", "eura_is_wrong", "messy"}
)
#: `false_closure` is DELIBERATELY ABSENT. Its shape is closure vocabulary that is
#: not a close, and labelling it closure-mode would prejudge the thing it tests.
_CLOSURE_PACKS = frozenset(
    {"closure", "lock_as_request", "lock_repeated", "endgame_combined"}
)


def _persona_mode(
    *, pack: str = "", messy: bool = False, scripted: bool = False
) -> str:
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

    def __init__(
        self, occasion: str = _DEFAULT_OCCASION, replies: tuple[str, ...] | None = None
    ) -> None:
        self._n = 0
        self._lines = tuple(
            r.format(occasion=occasion) for r in (replies or self._REPLIES)
        )

    async def generate(
        self, messages: list[dict], max_tokens: int = 200, temperature: float = 0.8
    ) -> str:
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
        # A dry run must still show a PINNED PHOTO reaching the turn it was pinned to — that
        # wiring is the whole thing --dry-run is for, and a fixture that drops the argument
        # would report the plumbing works when the photo never left the caller.
        photo = kwargs.get("verdict_photo")
        verdict = (
            {"derived": {"disposition": "works"}, "_dry_photo": photo}
            if photo
            else None
        )
        return {
            "user_id": user_id,
            "response": f"(dry) turn {self._n}: navy blazer over the white oxford, dark indigo denim.",
            "intent": "coaching",
            "latency_ms": 0,
            "knowledge_fired": [],
            # Canned, but PRESENT: --dry-run exists to prove the wiring, and a fixture that
            # omits the timing keys would report the B1 instrumentation working when nothing
            # was carried. The values are fiction and are never published (a dry run does not
            # publish), the SHAPE is the assertion.
            **(
                {
                    "verdict": verdict,
                    "verdict_active": True,
                    "reasoner_ms": 11400,
                    "a_ms": 3657,
                    "b_ms": 4670,
                }
                if verdict
                else {}
            ),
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


async def _write_shop_report(
    run_dir: Path, run: CoachRun, mcp: object, label: str = ""
) -> Path | None:
    """Write `shop_report.html` — the run as a reviewer has to see it: every turn's words
    with the product cards and reference cards that shipped beside them, images baked in.

    WHY THIS IS AN MCP CALL AND NOT LOCAL RENDERING. The card renderer and the image-baking
    helpers live in `backend/`, which the harness deliberately does not import — it speaks to
    the backend over stdio and nothing else. Asking the server that already holds those
    modules keeps that boundary AND satisfies "reuse the renderer rather than write a second
    one": the HTML here comes off the same `services/mart/harness/shop_report.py` behind the
    mart harness's own shop views.

    WRITTEN EVEN WHEN THE RUN RETURNED NOTHING. An empty report says "this batch surfaced no
    products", which is a finding — a MISSING report says nothing at all, and after a
    commerce batch the two get read the same way.

    Never fatal: the transcript and scorecard are the run's primary artifacts, and losing a
    finished run to a rendering error would be the worse trade.
    """
    call = getattr(mcp, "_call", None)
    if call is None:
        return None  # --dry-run: nothing real to render
    turns = [
        {
            "n": t.n,
            "user": t.said,
            "eura": t.eura,
            "stash": t.shop_stash,
            "products": t.products,
            "reference_cards": t.reference_cards,
            # The one thing a picture cannot show: whether a turn returned nothing because
            # nothing matched, or because the gate was never opened.
            "note": (
                "shop gate OFF for this turn — no search ran"
                if t.shop_enabled is False and not t.products
                else (t.error or "")
            ),
        }
        for t in run.turns
    ]
    n_products = sum(len(t["products"] or []) for t in turns)
    n_cards = sum(len(t["reference_cards"] or []) for t in turns)
    try:
        res = await call(
            "shop_report_html",
            {
                "turns": turns,
                "title": f"Coach run — {label or run.persona_id}",
                "meta": (
                    f"{run.user_id} · {len(run.turns)} turns · "
                    f"{n_products} product(s) · {n_cards} reference card(s)"
                ),
            },
        )
    except Exception as e:  # noqa: BLE001 — see the docstring
        run.notes.append(f"shop_report: {type(e).__name__}: {e}")
        return None
    html = res.get("html") if isinstance(res, dict) else None
    if not isinstance(html, str) or not html.strip():
        run.notes.append("shop_report: the server returned no html")
        return None
    out = run_dir / "shop_report.html"
    out.write_text(html, encoding="utf-8")
    return out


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
    shop: str = "default",
    shop_async: str = "immediate",
    cards: str = "default",
    verdict_photo: str = "",
    photo_folder: str = "",
    photo_turn: int = 1,
) -> int:
    persona = load_persona(persona_ref)
    pack_spec = PACKS.get(pack) if pack else None
    if pack and pack_spec is None:
        raise ScenarioError(
            f"unknown pack {pack!r} — choose from {', '.join(sorted(PACKS))}"
        )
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
    # A3 — WHICH TURN CARRIES WHICH PHOTO. A pack owns its images the same way it owns its
    # occasion and its length: if it pins any, a --verdict-photo alongside it is refused
    # rather than silently merged, because "turn 3 shows the jacket" and "turn 1 shows
    # whatever the caller passed" are two different tests and the artifact would name both.
    images: dict[int, str] = {}
    _fail_vision = False
    _fail_timeout: tuple[int, ...] = ()
    _fail_fork = False
    _camera_mode = False
    _format_checks: dict[int, dict] = {}

    # S7 -- READ OUTSIDE THE `images` BLOCK, and that is the whole point of this comment.
    #
    # `_fail_vision` is read inside it because a vision failure is only meaningful on a photo
    # turn. A TIMEOUT IS NOT: the defect it reproduces is a text turn, "i've got a funeral on
    # saturday" answered with "Sorry, that's taking longer than expected. Want to try again?".
    # Written inside that block first, and the timeout packs carry no images, so the branch
    # never ran, `_fail_timeout` stayed empty, and the pack produced a perfectly normal
    # four-turn conversation with nothing raised anywhere. It is the same shape as everything
    # else this round is about -- a value read in a branch that does not run -- and it survived
    # a passing MCP-level test of the same seam, which is why the check that caught it was a
    # transcript rather than an assertion.
    #
    # `fail_fork` has the same property and `coach_loop` says so at its own call site.
    #
    # 1-indexed turns, as a tuple rather than a bool, because the fallback has to be measured
    # AGAINST a normal turn: the assertion is that turn 1 keeps the occasion and turn 2
    # proceeds without the user having restated it.
    _ft = (pack_spec or {}).get("fail_timeout") or ()
    _fail_timeout = tuple(int(t) for t in _ft)
    if any(t < 1 or t > turns for t in _fail_timeout):
        raise ScenarioError(
            f"pack {pack!r} asks to time out turn(s) {_fail_timeout} but it has {turns} turns."
        )

    if pack_spec and pack_spec.get("images"):
        if verdict_photo:
            raise ScenarioError(
                f"pack {pack!r} pins its own images "
                f"({', '.join(f'turn {k}: {v}' for k, v in sorted(pack_spec['images'].items()))}); "
                "--verdict-photo would describe a different test. Drop one."
            )
        images = {int(k): str(v) for k, v in pack_spec["images"].items()}
        photo_folder = pack_spec.get("photo_folder") or photo_folder
        # F2 — a pack may declare that its photo turns must FAIL the look.
        _fail_vision = bool(pack_spec.get("fail_vision"))
        # W1.6 — and a pack may declare that the TEXT fork must fail, which is a different
        # branch entirely: `fail_vision` raises inside the photo call, `fail_fork` makes
        # `_await_text_verdict` return falsy so `rating_handlers:1759` ships the board-approved
        # repair line no run has ever selected.
        _fail_fork = bool(pack_spec.get("fail_fork"))
        # A0-FIDELITY (Phase E) — a pack may ask for the PROD frame door. Default off, and the
        # default is load-bearing: the twenty existing photo packs are the Phase D baseline, and
        # flipping them under this seam would re-baseline the round mid-flight. See the
        # camera_mode branch in eura_mcp/server.py for what the two doors differ on.
        _camera_mode = bool(pack_spec.get("camera_mode"))
    elif verdict_photo:
        images = {int(photo_turn): verdict_photo}

    # WORKSTREAM B — the format grid, read INDEPENDENTLY of images. A format instruction is
    # about the shape of her answer and does not need a photo to be graded, even though the
    # grid this round pairs every instruction with one.
    if pack_spec and pack_spec.get("format_checks"):
        _format_checks = {
            int(k): dict(v) for k, v in pack_spec["format_checks"].items()
        }

    if images:
        # Checked here rather than only in the loop: this runs before the MCP is spawned and
        # before a single coaching turn is paid for.
        if server != "eura":
            raise ScenarioError(
                f"--verdict-photo needs --server eura; sandbox_coach has no such argument "
                f"(got {server!r})"
            )
        out_of_range = [n for n in images if n < 1 or n > turns]
        if out_of_range:
            raise ScenarioError(
                f"image pinned to turn(s) {sorted(out_of_range)} but this run is {turns} turns — "
                "that photo would never be sent"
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
    scenario["persona_mode"] = _persona_mode(
        pack=pack, messy=messy, scripted=scripted_persona
    )
    if pack:
        scenario["pack"] = pack
    # IN THE RUN'S OWN RECORD, not only in the pack table. A photo run and a text run of the
    # same pack are different tests, and a scorecard that cannot say which one it was cannot
    # be compared to anything — the same argument `persona_mode` makes above.
    if images:
        scenario["images"] = {str(k): v for k, v in sorted(images.items())}
        if photo_folder:
            scenario["photo_folder"] = photo_folder
        # WHICH FRAME DOOR THIS RUN USED, by the same argument as the block above. Two runs of
        # one pack under the two seams classify intents differently, because only one of them
        # has Camera Mode on. A run.json that cannot say which door it came through cannot be
        # compared to the other one.
        scenario["camera_mode"] = bool(_camera_mode)
    # X3's SUBTASK TABLE NEVER REACHED THE SCORER (found 2026-08-26, writing the
    # grooming pack). `score_coach_run` reads `scenario.get("subtasks")`, `scenario`
    # is built four lines up from the occasion and in_play alone, and nothing ever
    # copied the pack's table across — so `subtask_coverage` was `{}` on every run
    # ever scored and the "compound request N/M addressed" line never rendered.
    #
    # Same shape as the E1a finding one round earlier: a gate reading a field that
    # never arrives. `compound_domains` has carried a subtasks table since the
    # calibration round and it has measured nothing the whole time — which is why
    # PACK 4 below could not have been graded on the assertion the board wrote for it.
    if pack_spec and pack_spec.get("subtasks"):
        scenario["subtasks"] = pack_spec["subtasks"]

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
            _ScriptedVLLM(
                occasion=occasion, replies=pack_spec["replies"] if pack_spec else None
            )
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
            user_id = (
                f"{prefix}coach_{persona.id}_{stamp[9:15]}{os.getpid() % 1000:03d}"
            )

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
                shop=shop,
                shop_async=shop_async,
                cards=cards,
                images=images,
                photo_folder=photo_folder,
                fail_vision=_fail_vision,
                fail_timeout=_fail_timeout,
                fail_fork=_fail_fork,
                camera_mode=_camera_mode,
                format_checks=_format_checks,
                out_path=run_dir / "run.json",
                # The point of the mode: preserve what onboarding produced.
                reset_first=not onboarded,
                seed_profile=not onboarded,
            )
            # RENDERED BEFORE THE MCP IS CLOSED, and that is the whole reason this sits
            # inside the try rather than beside the transcript write below. The report is
            # built by asking the server (see _write_shop_report), and `close()` drops the
            # session — so rendering after the finally raised "MCPClient.spawn() must be
            # awaited before calling tools" on every run, non-fatally, which is the worst
            # kind: the run completed, the scorecard was clean, and the commerce artifact
            # was simply absent. Caught on the first live run of this change.
            await _write_shop_report(run_dir, run, mcp, label=f"{persona.id} · {mode}")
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
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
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
    ap.add_argument(
        "--user-id", default="", help="override the test user id (prefix is enforced)"
    )
    ap.add_argument(
        "--backend",
        type=Path,
        default=None,
        help="backend dir holding the MCP servers (default: ~/eura-repo/backend)",
    )
    ap.add_argument(
        "--out", type=Path, default=RUNS, help=f"artifact dir (default {RUNS})"
    )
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
    # X3 (2026-08-26) — THE COMMERCE GATE HAD NO PATH TO A RUN. `EURA_SHOP_ENABLED` is
    # OFF in main and on the harness box, so every coaching run ever fired inherited the
    # deflection: `should_i_buy` is written explicitly for the flag-off shape, and there
    # was no way to run the other arm at all. A commerce batch without this measures the
    # config, not the product.
    ap.add_argument(
        "--shop",
        choices=("default", "on", "off"),
        default="default",
        help="commerce gate for the whole run. 'default' inherits EURA_SHOP_ENABLED "
        "(OFF), 'on' runs the real product search — REAL SerpAPI CALLS, one per shop "
        "turn — and 'off' forces the deflection arm.",
    )
    ap.add_argument(
        "--cards",
        choices=("default", "on", "off"),
        default="default",
        help="VISUAL CARD gate for the whole run. 'default' inherits "
        "EURA_VISUAL_CARDS_ENABLED, which is OFF and unset on every dev machine — which is "
        "why no wave has ever exercised a card path and every run reports outcome=flag_off. "
        "'on' switches the surface on so the strip and its outcome tokens are real. Separate "
        "from --shop on purpose: a card is a comprehension aid, a product is commerce, and "
        "the two flags ship and roll back independently.",
    )
    ap.add_argument(
        "--shop-async",
        dest="shop_async",
        choices=("immediate", "deferred"),
        default="immediate",
        help="'immediate' (default) awaits the background search and narrates INSIDE the "
        "turn, so the products are in the run. 'deferred' is the prod-shaped later-turn "
        "narration and usually ends the run before anything is observed.",
    )
    # A2/A3 (2026-08-26) — EURA'S CORE INTERACTION HAD NO PATH TO A RUN. Every scenario ever
    # fed to her through this driver was text; `send_message` has taken `verdict_photo` since
    # the coaching-fork seam landed and nothing here could reach it.
    ap.add_argument(
        "--verdict-photo",
        dest="verdict_photo",
        default="",
        help="a Drive FILENAME (or a local path) sent as the photo on --photo-turn. Runs the "
        "REAL reasoner on real pixels, unlike the scripted camera_result path. Refused "
        "alongside a --pack that pins its own images.",
    )
    ap.add_argument(
        "--photo-folder",
        dest="photo_folder",
        default="",
        help="Drive folder the filename lives in, e.g. 'Eura flat garments'. A name rather "
        "than a path is what makes the run reproducible on another machine.",
    )
    ap.add_argument(
        "--photo-turn",
        dest="photo_turn",
        type=int,
        default=1,
        help="which turn carries --verdict-photo (default 1, the cold-open case). Position is "
        "the variable: turn 1 is a photo with no context, a later turn is a photo after it.",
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
                args.shop,
                args.shop_async,
                args.cards,
                args.verdict_photo,
                args.photo_folder,
                args.photo_turn,
            )
        )
    except ScenarioError as e:
        print(f"persona: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
