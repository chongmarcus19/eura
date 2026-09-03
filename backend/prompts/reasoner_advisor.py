"""(d) REASONER-AS-ADVISOR — render the full structured reasoning for the coaching layer.

Board #476 (Marcus) -> #477 (scope) -> #478 (CD disposition, boundary RATIFIED).

Until (d), the entire coaching<->reasoner interface was five scalars pulled out of a whole
VerdictArtifact (disposition, judgment, whats_carrying_it, fixes[0].fix, situation.bridge) — a
disposition label and a one-line bridge. Everything else the reasoner worked out was dropped on the
floor: all four mechanics, every break past the first, the occasion read, lane alignment, the ranked
alternatives. So coaching could only ever relay ONE pre-chosen sentence, and a user who asked about
something else got the pre-chosen sentence anyway.

This module renders the reasoner's THREE reads — B's taste-blind mechanical read, the situation
layer's occasion read, C's taste-bearing read — as one block for the coaching call, so coaching (the
only layer that holds conversation history, taste identity and the user's actual words) can choose
what to lead with. Reasoner is the brain; coaching is the mouth.

THE BOUNDARY (board #478 Q2, RATIFIED — evolves #438, does not undermine it):
  REASONER OWNS (inviolable): the disposition/level, the existence and severity of breaks, the
    occasion read, the SUBSTANCE of any fix voiced, never a numeric score, and no fabricating a
    mechanic or a fix that is not in the artifact.
  COACHING OWNS: WHICH handed item leads (given the user's words), how much to say, the wording,
    whether to name an alternative, and answering a follow-up out of the mechanics.

CURATED, NOT DUMPED (#477): more surface in view is not automatically better — the spoken line is
still capped under 30 words, so a block that lists everything buys a laundry list or a vague hedge.
Non-working mechanics carry their full assessment (they are the problems); working ones are named
only, with whats_carrying_it as the positive B already ranked for us; fixes are capped at the top
two; breaks are severity-ordered and capped.

SHAPE (#477): the block goes in the USER MESSAGE, never the system prompt — the verdict is per-turn
volatile while the fork system prompt is a byte-copy under a drift test, and a user message outranks
a system section anyway (#367). Pure function, no I/O, so it is reusable by (d2) follow-up turns and
slice 3B without a second projection growing somewhere else.

NOT per-garment and NOT per-break alternatives (#477 corrections, accepted at #478): B emits
per-MECHANIC and C's fixes are 1:1 to breaks and ranked ACROSS them. Rendering what does not exist
would mean a frozen-schema bump; measure whether what exists is enough first.
"""

from __future__ import annotations

from typing import Any

# The four mechanics B emits, in the order they are rendered. Fixed, not read off the payload, so a
# malformed extra key cannot inject text into the coaching call.
_MECHANICS = ("proportion", "color", "fit", "layering")

# Truncation budget per field. Matches the discipline already in the narrator: enough to carry the
# substance, short enough that no single field can crowd out the rest of the block.
_ASSESSMENT_CAP = 200
_BREAK_CAP = 180
_FIX_CAP = 200
_LINE_CAP = 250

# How many of each list survive curation.
_MAX_BREAKS = 3
_MAX_FIXES = 2

_SEVERITY_ORDER = {"major": 0, "minor": 1}


def _clean(value: Any, cap: int) -> str:
    """Coerce a payload field to trimmed prompt text. Non-strings render empty rather than as their
    repr — a stray dict/list in the artifact must not leak braces into the coaching call."""
    if not isinstance(value, str):
        return ""
    return value.strip()[:cap]


def _mechanics_lines(verdict_block: dict[str, Any]) -> list[str]:
    """B's mechanical read. Non-working mechanics keep their assessment (they are what is wrong);
    working ones are named only (the positive B already ranked is whats_carrying_it)."""
    mechanics = verdict_block.get("mechanics")
    if not isinstance(mechanics, dict):
        return []
    lines: list[str] = []
    holding: list[str] = []
    for name in _MECHANICS:
        note = mechanics.get(name)
        if not isinstance(note, dict):
            continue
        status = _clean(note.get("status"), 20).lower()
        assessment = _clean(note.get("assessment"), _ASSESSMENT_CAP)
        if status == "working":
            holding.append(name)
        elif assessment:
            # 'minor' and 'broken' both mean something is off; the severity of the CONSEQUENCE is
            # carried by breaks, so the status word here is descriptive, not a second grading.
            lines.append(f"  - {name} ({status or 'off'}): {assessment}")
    if holding:
        lines.append(f"  - holding up fine: {', '.join(holding)}")
    return lines


def _breaks_lines(verdict_block: dict[str, Any]) -> list[str]:
    """Breaks, worst first. Severity is the reasoner's call — coaching may choose which to voice but
    never re-grades one."""
    breaks = verdict_block.get("breaks")
    if not isinstance(breaks, list):
        return []
    usable = [b for b in breaks if isinstance(b, dict) and _clean(b.get("what"), _BREAK_CAP)]
    usable.sort(key=lambda b: _SEVERITY_ORDER.get(_clean(b.get("severity"), 10).lower(), 2))
    lines = []
    for b in usable[:_MAX_BREAKS]:
        severity = _clean(b.get("severity"), 10).lower() or "minor"
        mechanic = _clean(b.get("mechanic"), 20)
        where = f" ({mechanic})" if mechanic else ""
        lines.append(f"  - [{severity}]{where} {_clean(b.get('what'), _BREAK_CAP)}")
    return lines


def _situation_lines(verdict: dict[str, Any], verdict_block: dict[str, Any]) -> list[str]:
    """The situation layer's occasion read + B's descriptive 'where it belongs'. Occasion fit is a
    SEPARATE read from the garment verdict (board #435 §5) — a good outfit can be wrong for a room."""
    sit = verdict.get("situation_block")
    sit = sit if isinstance(sit, dict) else {}
    lines: list[str] = []
    # NO occasion stated -> the pipeline writes a STRUCTURAL occasion_fit="on" (run_ab skips the
    # situation call entirely; there is nothing for the outfit to be wrong FOR). Rendering that as
    # "right for where he's headed" would hand coaching a fact nobody established — on the Case-A
    # turn, the most common one, where she has not yet asked where he is going. B's occasion_read
    # below is DESCRIPTIVE ("where this outfit belongs") and stays; the FIT judgement does not.
    # V6 — THE WEATHER LINE, FIRST, and outside the stated-occasion branch on purpose. He can be
    # cold on a turn where nobody said where he is going, and the old block could only talk about
    # the weather inside `if subject_occasion:`. Marcus's order is weather, then occasion, then
    # garment; a line that only exists when an occasion does cannot be first.
    thermal = _clean(sit.get("thermal"), 20).lower()
    if thermal == "underdressed":
        lines.append("  - HE WILL BE COLD in this — that outranks everything else on this list")
    elif thermal == "overdressed":
        lines.append("  - he will be too warm in this — say so before anything about the look")
    if _clean(sit.get("precipitation"), 20).lower() == "needs_cover":
        lines.append("  - IT IS COMING DOWN — he needs cover, whatever else is true about the outfit")

    subject = verdict.get("subject")
    subject_occasion = _clean(subject.get("occasion"), 120) if isinstance(subject, dict) else ""
    if subject_occasion:
        # Glossed in ENGLISH, never as the raw enum — 'on'/'borderline' read as ordinary words, but a
        # schema token in view is a schema token spoken (see the lane rendering below).
        reads = {
            "on": "right for where he's headed",
            "borderline": "a real register clash for the occasion, but bridgeable",
            "off": "genuinely wrong for the setting, and not bridgeable",
            "conditional": "depends on which reading of the occasion turns out to be true",
        }
        gloss = reads.get(_clean(sit.get("occasion_fit"), 20).lower(), "")
        if gloss:
            lines.append(f"  - for '{subject_occasion}': {gloss}")
        clashes = _clean(sit.get("what_clashes"), _LINE_CAP)
        if clashes:
            lines.append(f"  - what reads off for the occasion: {clashes}")
        bridge = _clean(sit.get("bridge"), _LINE_CAP)
        if bridge:
            lines.append(f"  - the one move that bridges it: {bridge}")
        if sit.get("needs_clarification"):
            hinges = _clean(sit.get("hinges_on"), 120) or "the setting"
            lines.append(f"  - this read HINGES on {hinges} — do not commit past what is known")
    elif sit.get("needs_clarification"):
        # NO OCCASION STATED (photo 7 / P1). The fit judgement is correctly withheld above — but the
        # FACT that nobody said where he is going is itself worth handing over, and it used to be
        # trapped inside the `if subject_occasion:` branch. Without it coaching sees a read with no
        # occasion line at all, and cannot tell "no room was named" from "the room section came back
        # empty" — which is the difference between asking one short question and inventing an answer.
        hinges = _clean(sit.get("hinges_on"), 120) or "where he's going"
        lines.append(f"  - NOBODY HAS SAID {hinges.upper()} — the garments are read, the room is not")
        lines.append("  - do NOT tell him it works for where he is headed; nobody has established that")
    belongs = _clean(verdict_block.get("occasion_read"), _LINE_CAP)
    if belongs:
        lines.append(f"  - where this outfit belongs, descriptively: {belongs}")
    return lines


def _fix_line(fix: dict[str, Any], index: int) -> str:
    """One ranked fix, with the taste lane it serves and whether it is a substitution or a gap.

    The closet item is referenced by its SOURCE, never by item_id — the narrator holds an id, not a
    description, and an id spoken aloud is the loudest register bleed available.
    """
    text = _clean(fix.get("fix"), _FIX_CAP)
    parts = []
    lane = _clean(fix.get("taste_direction"), 60)
    if lane:
        parts.append(f"serves his {lane} lane")
    source = _clean(fix.get("source"), 40)
    if source == "substitute_from_closet":
        parts.append("something he already owns")
    elif source == "gap":
        parts.append("he does not have this — ask before assuming he does")
    tail = f" ({'; '.join(parts)})" if parts else ""
    return f"      {index}. {text}{tail}"


def _taste_lines(verdict: dict[str, Any]) -> list[str]:
    """C's taste-bearing read: lane alignment (RECOGNITION only), recognition, ranked fixes,
    enhancement. Lane alignment never lowers the verdict — that invariant is enforced upstream in
    c_invariance.py; the wording here must not invite coaching to re-litigate it."""
    fit_block = verdict.get("fit_block")
    fit_block = fit_block if isinstance(fit_block, dict) else {}
    lines: list[str] = []
    alignment = fit_block.get("direction_alignment")
    aligned = _clean(alignment.get("aligned"), 20).lower() if isinstance(alignment, dict) else ""
    # The raw enum NEVER reaches the model — 'on_lane' in view is 'on-lane' spoken, and an underscored
    # schema token is the most quotable register bleed in the block. English gloss only.
    reads = {
        "on_lane": "squarely his usual lane",
        "adjacent": "a step off his usual lane",
        "off_lane": "off his usual lane — RECOGNITION ONLY, never a criticism and never a reason to mark it down",
    }
    if reads.get(aligned):
        lines.append(f"  - lane: {reads[aligned]}")
    recognition = _clean(fit_block.get("recognition"), _LINE_CAP)
    if recognition:
        lines.append(f"  - worth recognising: {recognition}")
    # Cluster R commit B: the TASTE why, replacing the invented one. disagreement_register and
    # _OPINION_HOLD_22 both told her to compose "[your pick] would've been [reason]" out of nothing;
    # this is the real reason, so those blocks come out on a reasoned turn.
    taste_why = _clean(fit_block.get("taste_why"), _LINE_CAP)
    if taste_why:
        lines.append(f"  - why that direction suits him: {taste_why}")
    # The STANCE. Glossed to English like `lane` above — a bare "steer" is the most quotable register
    # bleed in the block. Marcus ruled at #522 that a departure from his lane is NEVER a reason to
    # redirect him, so `agree` carries that instruction explicitly rather than leaving it to be
    # inferred from an absence.
    stances = {
        "direct": "BE DIRECT — this is under the formality floor for where he is going. Say so plainly; "
        "that is not a matter of preference.",
        "steer": "STEER — the floor is fine, but something inside the outfit is not executing. "
        "Acknowledge what works, then point at that.",
        "agree": "AGREE — back his choice. If this is a departure from his usual, SAY SO AND MEAN IT, "
        "then help him execute it well. NEVER steer him back toward his usual lane.",
    }
    stance = stances.get(_clean(fit_block.get("register"), 20).lower())
    if stance:
        lines.append(f"  - stance: {stance}")
    fixes = fit_block.get("fixes")
    fixes = (
        [f for f in fixes if isinstance(f, dict) and _clean(f.get("fix"), _FIX_CAP)] if isinstance(fixes, list) else []
    )
    # C2: ON A HARD OCCASION MISMATCH, THE GARMENT FIXES DO NOT TRAVEL. Suppressing them in the
    # narrator's candidate list alone is not a fix — this block is the OTHER road into the same
    # prompt, and it carries them under a heading that says "voice ONE". At a funeral that is how
    # "tuck the shirt in" gets said over "this is not right for where you're going".
    #
    # Same branch as the narrator's, deliberately: `no` requires occasion_fit `off`, a hard
    # non-bridgeable mismatch. An `almost` keeps its fixes, because there the fix is a real answer.
    if fixes and _floor_dispositive(verdict):
        lines.append(
            "  - the garment fixes are WITHHELD: this is a hard occasion mismatch, and a small "
            "adjustment offered here would tell him the outfit is nearly right when it is not"
        )
        fixes = []
    if fixes:
        lines.append("  - fixes, RANKED by the brain (voice ONE):")
        lines.extend(_fix_line(f, i) for i, f in enumerate(fixes[:_MAX_FIXES], start=1))
    enhancement = _clean(fit_block.get("enhancement"), _LINE_CAP)
    if enhancement:
        lines.append(f"  - nothing is broken; the optional lift if it fits: {enhancement}")
    follow_up = fit_block.get("follow_up")
    if isinstance(follow_up, dict):
        intent = _clean(follow_up.get("prompt_intent"), 160)
        if intent:
            lines.append(f"  - open question worth asking rather than assuming: {intent}")
    return lines


def _floor_dispositive(verdict: dict[str, Any]) -> bool:
    """C2: is this a `no` driven by the ROOM rather than by the garments?

    Read from the artifact rather than passed in, so this block and the narrator's candidate list
    branch on the same condition computed from the same source. They are two roads into one coaching
    prompt, and a fix applied to only one of them is not a fix — it is a fix plus a way around it.
    """
    disposition = ((verdict.get("derived") or {}).get("disposition") or "").strip().lower()
    sit = verdict.get("situation_block")
    fit = (sit or {}).get("occasion_fit", "") if isinstance(sit, dict) else ""
    return disposition == "no" and _clean(fit, 20).lower() == "off"


def _subject_lines(verdict: dict[str, Any]) -> list[str]:
    """P9 (2026-08-12): SAY WHEN THE FRAME HELD MORE THAN ONE OUTFIT.

    Photo 9 of the audit has two people. OBSERVATION read one, THE READ the other, and coaching
    blended them into a composite of neither. The perception stage now PICKS, and picking silently
    would trade a blended answer for a confident answer about possibly the wrong person — which is
    the same failure with better manners.

    So the choice is handed to coaching, which is the only layer that can resolve it: it can ask.
    Marcus's ruling at D3 is overview-both-then-ask, and the ask is worth one turn because getting
    it wrong means every later turn coaches somebody who is not there.
    """
    perception = verdict.get("perception")
    subjects = (perception or {}).get("subjects") if isinstance(perception, dict) else None
    if not isinstance(subjects, dict):
        return []
    try:
        count = int(subjects.get("count", 1))
    except (TypeError, ValueError):
        return []
    if count < 2:
        # A8 (Phase E) — THE SINGLE-SUBJECT CASE, WHICH THIS FUNCTION COULD NEVER REACH.
        #
        # F11: five of five third-party photos were accepted as the user and none asked whose
        # photo it was. This was the only place that could have asked, and `count >= 2` made a
        # celebrity shot -- count 1 -- structurally indistinguishable from his own mirror
        # selfie. The mechanism was never a threshold; there was no provenance concept at all.
        #
        # GATED ON PROVENANCE, NOT ON COUNT (Marcus's ruling). Every ordinary rate-me photo is
        # also count 1, so a count-based ask would fire on all of them -- which is how the
        # literal reading of the exit criterion passes while making the product worse. "unknown"
        # is treated as the user, deliberately: a tripod shot of him and a candid of a stranger
        # look identical, and interrupting him to ask whose photo it is while he stands in front
        # of his own mirror is the worse error.
        #
        # SHE ASKS, SHE DOES NOT REFUSE. The reference-photo use case is the point of the
        # feature -- showing her someone whose style he likes is a thing to encourage. The line
        # asks whose it is and keeps analysing either way.
        if str(subjects.get("provenance") or "").lower() == "third_party":
            return [
                "  - THIS LOOKS LIKE SOMEONE ELSE, not the person you are talking to — a "
                "candid, an editorial shot, or a screenshot rather than a selfie or mirror shot.",
                "  - Read the look as you normally would, and ASK whether it is him or a "
                "reference before you say anything about HIS proportions, HIS colouring or what "
                "HE owns. Do not refuse it: showing you a style he likes is the point.",
            ]
        return []
    reading = _clean(subjects.get("reading"), 160) or "the most prominent one"
    return [
        f"  - THERE ARE {count} PEOPLE IN THIS PHOTO. The read above is about {reading} ONLY.",
        "  - Say briefly that you can see more than one look, then ASK which one is his before "
        "committing. Do not coach both, and do not silently assume.",
    ]


#: F6 — how many observed garments the frame block names. Bounded for the same reason
#: `_MAX_BREAKS` is: the block is a selection, not a dump, and an unbounded list at a 30-word
#: cap invites her to read it out. Six covers a full outfit head to toe with an accessory.
_MAX_IN_FRAME = 6

#: Per-garment attributes worth carrying, in the order a stylist would say them. `role` is
#: omitted deliberately — it is a schema label, not a word anyone speaks.
_GARMENT_ATTRS = ("colorway", "pattern", "material", "fit_descriptors")


def _in_frame_lines(verdict: dict[str, Any]) -> list[str]:
    """WHAT IS IN FRAME — the observed garments, with their concrete attributes.

    THIS IS THE DISCARD AUDIT'S ANSWER, AND IT MOVED THE ITEM. W4 booked "OBSERVATION plus THE
    READ make a median of fourteen concrete terms available and she speaks two; the coaching
    stage is discarding 93 percent". The coaching stage cannot discard what it was never shown:
    `render_advisor_block` never read `perception.garments` at all. `_subject_lines` touches
    only `perception["subjects"]`. Every colorway, pattern, material and fit descriptor died at
    the PROMPT BOUNDARY, and what reached the coaching call was five judgment scalars. She was
    compressing five phrases into two, not fourteen into two.

    So this block is where F6 lives, and F1 needs the same lines for a different reason: a model
    that cannot see WHICH garments were observed cannot scope a claim to them. Coverage labels
    ride along for exactly that — "not in this frame" is what turns an unscoped verdict about
    the shoes into run 6's "Didn't catch the shoes in that frame. Show me?", which is the
    reference behaviour and which counts AS grounding rather than against it.
    """
    perception = verdict.get("perception")
    if not isinstance(perception, dict):
        return []
    garments = [g for g in (perception.get("garments") or []) if isinstance(g, dict)]
    if not garments:
        return []

    lines: list[str] = []
    for garment in garments[:_MAX_IN_FRAME]:
        desc = _clean(garment.get("description"), 60)
        if not desc:
            continue
        # PER TERM, NOT PER FIELD, and the first version got this wrong. `fit_descriptors` is a
        # LIST; joining it before the check tested "high-waisted, loose" against a description
        # reading "grey high-waisted trousers", found no match, and re-emitted a term already
        # in the line. At a 30-word cap a duplicated term costs a real one.
        candidates: list[str] = []
        for key in (*_GARMENT_ATTRS, "colors"):
            value = garment.get(key)
            for term in value if isinstance(value, list) else [value]:
                term = _clean(term, 40)
                if term:
                    candidates.append(term)

        attrs: list[str] = []
        low = desc.lower()
        for term in candidates:
            # A term already inside the description is not a second term.
            if term.lower() in low or any(term.lower() == a.lower() for a in attrs):
                continue
            attrs.append(term)
        lines.append(f"  - {desc}" + (f" ({'; '.join(attrs[:3])})" if attrs else ""))

    framing = perception.get("framing") if isinstance(perception.get("framing"), dict) else {}
    missing = [str(r) for r in (framing.get("occluded") or []) if r]
    if missing:
        # NAMED, NOT COUNTED. "I didn't catch the shoes" is answerable; "part of the outfit was
        # occluded" is not, and the difference is whether she can scope to the region he asked
        # about or only gesture at a gap.
        lines.append(
            f"  - NOT IN THIS FRAME: {', '.join(missing[:4])}. You did not see "
            f"{'these' if len(missing) > 1 else 'this'}. Do not judge "
            f"{'them' if len(missing) > 1 else 'it'} — if he asks, say you did not catch "
            f"{'them' if len(missing) > 1 else 'it'} and ask for another look."
        )
        # K3 — SHE VOLUNTEERS IT INSTEAD OF WAITING TO BE ASKED. The line above is conditional on
        # HIM asking, and the founders asked for the opposite: "she should know when she can't see
        # it -- she should ask, hey, I can't see your shoes, what are you wearing." They separately
        # named that moment as the natural camera invitation.
        #
        # Only for a role a fix would depend on, and only with an occasion in play: a role is
        # load-bearing when there is a room to be right for, and asking about a garment nobody was
        # going to mention is noise. The ask is a QUESTION ABOUT SOMETHING UNSEEN and must never
        # read as a reference to something owned -- that is the line between this and Phase I's
        # invented-garment arm.
        # Imported at call time, matching this file's own pattern for EURA_COACHING_LEAD below:
        # the flag is read from os.getenv at config import, so a local import keeps a test's
        # importlib.reload of the config module visible here without reloading this one.
        from services.reasoner.config import EURA_K3_UNSEEN_FIX_GUARD, K3_FIX_RELEVANT_ROLES

        if EURA_K3_UNSEEN_FIX_GUARD:
            relevant = [r for r in missing if str(r).strip().lower() in K3_FIX_RELEVANT_ROLES]
            if relevant and _occasion_is_stated(verdict):
                # A stylist says "shoes", not "footwear". The schema role is a slot name, and
                # reading it out loud is the pipeline-vocabulary leak the persona tail already bans.
                what = ", ".join(_K3_SPOKEN_ROLE.get(r.strip().lower(), r) for r in relevant[:2])
                lines.append(
                    f"  - ASK ABOUT {what.upper()}, BEFORE any fix that would depend on "
                    f"{'them' if len(relevant) > 1 else 'it'}: say plainly that you cannot see "
                    f"{'them' if len(relevant) > 1 else 'it'} and ask what he is in — "
                    f'"I can\'t see your {what}, what are you wearing?" That is a QUESTION about '
                    "something you did not see, never a guess about something he owns. If he offers "
                    "to show you, take it — ask for a look at the whole fit."
                )
    return lines


#: role -> what a person calls it. Slot names are internal vocabulary.
_K3_SPOKEN_ROLE = {"footwear": "shoes", "bottom": "trousers"}


def _occasion_is_stated(verdict: dict[str, Any]) -> bool:
    """Is there a room for a garment to be right or wrong FOR.

    K3 asks only when there is. With no occasion the situation layer writes occasion_fit "on"
    STRUCTURALLY (there is nothing to be wrong for), so an ask would be about a role nothing was
    going to depend on.
    """
    sit = verdict.get("situation_block")
    if isinstance(sit, dict) and str(sit.get("for_occasion") or "").strip():
        return True
    subj = verdict.get("subject")
    return bool(isinstance(subj, dict) and str(subj.get("occasion") or "").strip())


# WHAT IS NOT HERE, AND WHY IT WAS TAKEN OUT BEFORE IT SHIPPED.
#
# This block carried a second section — FROM MEMORY, NOT FROM THIS PHOTO — naming the slots whose
# only evidence is closet state, so the model is told not to state them as what he is wearing.
# That is the instruction F1 wants most, because it is run 10's substitution in one line.
#
# It was UNREACHABLE. Nothing passed the coverage map: `render_advisor_block` takes the verdict
# and nothing else, and `closet_only` cannot be derived from a verdict at all — it needs the
# session's closet state, which this module never sees. The branch fired only in its own test.
# That is the round's signature failure — a value computed for a reader that never receives it —
# committed inside the change that names it, so it comes out rather than shipping as a section
# a reader would believe was live.
#
# THE FOLLOW-UP IS REAL: thread the closet state into `render_advisor_block` (its callers in
# `rating_handlers` and `selection_handlers` both have `self.state`) and restore the section.
# Until then the closet-only instruction is NOT shipped, and F1 leans on the gates rather than
# on the prompt for that half — which is the safer half to lean on anyway.


def render_advisor_block(verdict: dict[str, Any] | None) -> str:
    """Render the reasoner's full structured reasoning for the coaching call.

    Returns "" when there is nothing renderable — the caller keeps its own guards and decides whether
    that means falling back to prod. Sections that are empty are OMITTED rather than rendered as
    "(none)": an absent section is a signal about B/C on that turn, and a placeholder line invites
    coaching to remark on the absence.
    """
    if not isinstance(verdict, dict):
        return ""
    verdict_block = verdict.get("verdict_block")
    verdict_block = verdict_block if isinstance(verdict_block, dict) else {}

    sections: list[str] = []

    # FIRST, because it changes what every section below is ABOUT. A reader who takes the mechanical
    # read as a description of "the person in the photo" and only then learns there were two has
    # already formed the wrong sentence.
    subject_lines = _subject_lines(verdict)
    if subject_lines:
        sections.append("WHO THIS READ IS ABOUT:\n" + "\n".join(subject_lines))

    # BEFORE the mechanical read, because it is what that read is ABOUT. A judgment arriving
    # first is a judgment about an unnamed outfit, and she fills the gap from somewhere.
    in_frame = _in_frame_lines(verdict)
    if in_frame:
        sections.append("WHAT IS IN FRAME (what OBSERVATION actually saw):\n" + "\n".join(in_frame))

    mechanical: list[str] = []
    inner = verdict_block.get("verdict")
    judgment = _clean(inner.get("judgment"), _LINE_CAP) if isinstance(inner, dict) else ""
    if judgment:
        mechanical.append(f"  - the read: {judgment}")
    carrying = _clean(verdict_block.get("whats_carrying_it"), _LINE_CAP)
    if carrying:
        # K11 — THE LABEL SAID THE THING THE PROMPT BANS. _PHRASE_SUPPRESSION_TAIL forbids saying a
        # garment is "carrying" the outfit, and this line handed the coaching model those exact
        # words on the same turn, attached to an agent-phrased sentence about a garment. Measured
        # on the 2026-08-14 audit population, AFTER that ban shipped: 29 of 434 turns still made a
        # garment the agent, and 28 of the 29 were this family -- "the sport coat is doing a lot
        # for you", "the jacket's carrying this". A prompt cannot win against its own input.
        #
        # `compute_lead` in this same module already renders the identical field as "what is
        # working" (see the NOTHING IS BROKEN arm), so this is not a new framing -- it is the two
        # renderers agreeing. The FIELD keeps its name; only the words handed to the model change.
        mechanical.append(f"  - what is working: {carrying}")
    # Cluster R commit B: the MECHANICAL why — the physical cause, not the conclusion. This is the
    # reason `reasoning_moments` used to tell her to compose out of the pieces in front of her; it is
    # now worked out upstream, so that block comes out on a reasoned turn.
    mechanical_why = _clean(verdict_block.get("mechanical_why"), _LINE_CAP)
    if mechanical_why:
        mechanical.append(f"  - WHY, physically: {mechanical_why}")
    mechanical.extend(_mechanics_lines(verdict_block))
    breaks = _breaks_lines(verdict_block)
    if breaks:
        mechanical.append("  - what is breaking, worst first:")
        mechanical.extend(f"  {line}" for line in breaks)
    if mechanical:
        sections.append("MECHANICAL READ (garments only, taste-blind):\n" + "\n".join(mechanical))

    situation = _situation_lines(verdict, verdict_block)
    if situation:
        sections.append("OCCASION READ (a separate judgement from the garments):\n" + "\n".join(situation))

    taste = _taste_lines(verdict)
    if taste:
        sections.append("TASTE READ (this user specifically):\n" + "\n".join(taste))

    if not sections:
        return ""
    return "\n\n".join(sections)


# The selection rule that turns the block above from a data dump into coaching's job. Named apart
# from the renderer because it is the BOUNDARY (#478 Q2) in prompt form, not a projection of data.
FOLLOW_UP_RULE = (
    "HOW TO USE THE READ ABOVE — this is a FOLLOW-UP, not a new read:\n"
    "- You ALREADY gave him this read. Do NOT deliver it again, do not re-rate the outfit, do not "
    "re-open with the level. He is asking one thing; answer that one thing.\n"
    "- Answer it FROM the read above. That is what it is for — the colour question from the colour "
    "line, 'why not?' from what is breaking, 'what about the fit?' from the fit line.\n"
    "- IF THE READ DOES NOT COVER WHAT HE ASKED, SAY SO AND OFFER ANOTHER LOOK. Do not reason your "
    "way to an answer about a garment nobody assessed, and do not soften it into a general truth "
    "about that kind of garment. 'I didn't get a good look at the shoes — show me again?' is the "
    "right answer and it is not a failure.\n"
    "- Nothing above is a script. Most of it will not be said."
)

#: F9 — TARGET CONTINUITY. Appended to the follow-up injection when the turn names an aspect
#: and no garment. Run 9: "how should a blazer fit in the shoulder" answered correctly, then
#: "and what about sleeve length" answered about SHIRT sleeves under flannels. The inherited
#: subject was the blazer, and the baseline answer for the same pack had mentioned the jacket
#: cuff — so it is a regression, and it is invisible to the five-act rubric because the turn
#: classifies as `direct_question`, which carries no target at all.
TARGET_CONTINUITY_RULE = (
    "THE SUBJECT OF THIS QUESTION IS THE {subject}. He did not say so — he asked about an "
    "aspect of it, which means the thing you were both already discussing. Answer about the "
    "{subject}. Do not switch to a different garment that has the same aspect."
)


def compose_follow_up_rule(user_input: str, state: Any = None) -> str:
    """FOLLOW_UP_RULE, plus the inherited subject when this turn did not name one.

    ONE COMPOSER, TWO CALL SITES. Both follow-up injections in `selection_handlers` pass the
    rule as a bare constant; appending the continuity line at each of them is how two spellings
    of one answer drift apart — the same reason `focal_surface` was pulled out of `_scope_repair`.

    It also ADVANCES the subject, because reading and writing it in one place is the only way
    the two cannot disagree. A turn that names a garment moves the subject to it; a turn that
    names an aspect inherits; a turn that names neither clears it, so a genuine change of topic
    is not answered about a garment nobody mentioned.
    """
    if state is None:
        return FOLLOW_UP_RULE
    try:
        subject = advance_target_subject(user_input, state)
        # The line is only worth its words when the subject was INHERITED. If he named the
        # garment himself the model can already see it, and repeating it spends prompt on a
        # fact that is not in doubt.
        if subject and subject != _clean(_focal_of(user_input), 40):
            return FOLLOW_UP_RULE + "\n" + TARGET_CONTINUITY_RULE.format(subject=subject)
    except Exception:  # noqa: BLE001 — continuity must never cost the turn
        pass
    return FOLLOW_UP_RULE


def advance_target_subject(user_input: str, state: Any) -> str:
    """Move `last_garment_subject` to whatever this turn is about, and return it.

    A6 (Phase E) — EXTRACTED SO IT CAN BE CALLED ON EVERY TURN, not only on the two that
    happen to compose a follow-up rule.

    F9 has not moved in two rounds and this is why. The advance lived inside
    `compose_follow_up_rule`, whose only callers are the two follow-up injections in
    `selection_handlers`, so the subject was NEVER advanced on any turn that routed elsewhere --
    every rate_outfit, analyze_outfit, fashion_question and shop_for_item turn. The fixture's T2
    is a fashion_question about blazer fit, so it never reached the writer, and T3 inherited an
    empty string and answered about shirt sleeves.

    STILL ONE WRITER. The composer's docstring argues that reading and writing in one place is
    the only way the two cannot disagree, and that argument is right, so this is the same
    function moved up rather than a second copy placed beside it. The composer now calls it too.

    IDEMPOTENT, which is what makes calling it twice on one turn safe: a turn that names a
    garment resolves to that garment whatever `previous` holds; a turn that names an aspect
    resolves to `previous`, which the first call has already set to the same value; a turn that
    names neither clears it both times.

    Never raises.
    """
    try:
        from controller.coaching_keywords import inherited_subject

        previous = getattr(state, "last_garment_subject", None) or ""
        subject = inherited_subject(user_input or "", previous)
        state.last_garment_subject = subject or None
        return subject or ""
    except Exception:  # noqa: BLE001 — continuity must never cost the turn
        return ""


def _focal_of(text: str) -> str:
    try:
        from controller.coaching_keywords import focal_target

        return focal_target(text or "")
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# C1 — COMPUTE THE LEAD, DO NOT INSTRUCT IT.
#
# THE EVIDENCE, from the two cells the founders argued about. Photo 8 H4: ROOM's only clash is
# "The casual shoes are not suitable for a business formal setting" and coaching led with the
# SHIRT, never mentioning shoes. Photo 2 H1: ROOM's bridge is "Swap for blazer and dress shoes"
# and coaching said exactly that, VERBATIM, discarding both personas' taste fixes.
#
# Opposite selections. Same CHOOSE_RULE, same prompt, same model. That is not a rule that needs
# better wording — it is a model choosing arbitrarily between candidates handed to it as peers,
# and rewriting the rule would be the third attempt at instructing a coin flip.
#
# P1 settled the general question this run: every constraint written as a prompt rule failed on
# the fixture, and every one moved into code held. So the lead is RANKED HERE and named, and the
# rest of the read stays as context rather than as rivals.
#
# THE ORDER IS THE FOUNDERS' ORDER. Marcus: "weather first, occasion second, then the actual
# detailed outfit." Thermal is not in the artifact yet (V6 adds it), so the slot is left explicit
# rather than silently absent — a reader should be able to see what will fill it.
# ---------------------------------------------------------------------------


#: W2 — WHAT THE SPEECH ACT DEMANDS, when it demands something the artifact ranking cannot
#: supply. Each is a LEAD, in the same voice as the artifact-derived ones below, because the
#: whole point is that they enter the same slot and OUTRANK rather than sit beside.
#:
#: THE `{focal}` AND `{occasion}` SLOTS ARE FILLED FROM HIS WORDS, not from the read. That is
#: the inversion this workstream exists for: today the lead is computed from the verdict and
#: the utterance is not an input at all, so "and the shoes?" and "how does this look" produce
#: the same lead on the same photo.
_ACT_LEADS: dict[str, str] = {
    "focal_query": (
        "the {focal} — he asked about that one thing. Answer it from the read, or say plainly "
        "that you could not see it. Do not re-deliver the verdict."
    ),
    "change_request": (
        "a change — he asked what you would change. Name ONE, or say plainly that nothing "
        "should change and why. 'It's good' is not an answer to this question."
    ),
    "rejection": (
        "his rejection — he is moving off this outfit. Engage that. Do NOT approve what he is "
        "already leaving, and do not close the conversation."
    ),
}

#: DOUBT IS ITS OWN SHAPE, ruled by Marcus (board #6, 2026-08-27): act-default,
#: probe-permitted, never two questions running.
_DOUBT_ACT = (
    "what is actually weak — he is unsure, and you can SEE the problem. Name it and offer one "
    "move. Do not ask him what is wrong when the photo already says. Do NOT re-affirm the "
    "outfit: he just told you he is not convinced, and agreeing with yourself again is the "
    "failure this rule exists to stop."
)
_DOUBT_PROBE = (
    "one open question — he is unsure and the outfit reads clean, so you cannot name the weak "
    "point honestly. Ask what is not sitting right. Short and open, not multiple choice. He "
    "knows his own discomfort better than you do. Do NOT re-affirm the outfit."
)
_DOUBT_ACT_FORCED = (
    "a direction, even one you are not certain of — he is unsure and you asked him a question "
    "last turn. Two questions running is an intake form, not a stylist. Pick a move and say it."
)


def _doubt_lead(verdict: dict[str, Any] | None, asked_last_turn: bool) -> str:
    """Marcus's doubt ruling, in code rather than as a prompt rule.

    ACT WHEN THE IMAGE GIVES HER SOMETHING. A break or an occasion clash in the artifact IS
    something to work with, so she names it and offers a move — asking what is wrong when the
    photo already says is the deflection.

    PROBE ONLY WHEN GENUINELY UNCLEAR. No break, no clash: she cannot name a weak point
    honestly, and an open question beats a guess.

    NEVER TWO QUESTIONS RUNNING. If she probed last turn she acts this turn regardless, even
    into a direction she is not confident about.

    This is the one place probe-before-prescribe widens beyond an ambiguous occasion, and it
    widens exactly this far and no further — the consecutive cap is what stops it compounding.
    """
    if asked_last_turn:
        return _DOUBT_ACT_FORCED
    vb = verdict.get("verdict_block") if isinstance(verdict, dict) else None
    vb = vb if isinstance(vb, dict) else {}
    sit = verdict.get("situation_block") if isinstance(verdict, dict) else None
    sit = sit if isinstance(sit, dict) else {}
    has_break = any(isinstance(b, dict) and _clean(b.get("what"), _BREAK_CAP) for b in (vb.get("breaks") or []))
    has_clash = bool(_clean(sit.get("what_clashes"), _LINE_CAP)) and sit.get("occasion_fit") in (
        "borderline",
        "off",
        "conditional",
    )
    return _DOUBT_ACT if (has_break or has_clash) else _DOUBT_PROBE


def compute_lead(
    verdict: dict[str, Any] | None,
    *,
    act: str = "",
    focal: str = "",
    occasion: str = "",
    asked_last_turn: bool = False,
) -> str:
    """The ONE thing this turn is about, decided in code. Empty when there is nothing to lead on.

    W2 — THE SPEECH ACT OUTRANKS THE ARTIFACT, and that inversion is the whole fix. Before
    this, the ranking below read the verdict and the user's words were not an input at all, so
    "and the shoes?" and "how does this look" produced the same lead on the same photo. All six
    symptoms of the governing defect are that one fact.

    NOT A PROMPT RULE, on purpose. CHOOSE_RULE already says "start by asking what he actually
    wanted to know" and the baseline shows it losing. This function exists BECAUSE an earlier
    prompt rule lost a coin flip between candidates (C1, below); asking a second prompt rule to
    win where the first one did not would be the third attempt at instructing a coin flip.

    EVERY NEW ARGUMENT IS KEYWORD-ONLY AND DEFAULTED. `compute_lead(verdict)` is byte-identical
    to the pre-W2 behaviour, so a caller that has not been taught about acts is unaffected.
    """
    if not isinstance(verdict, dict):
        return ""

    # ---- THE SPEECH ACT FIRST ------------------------------------------------
    # An occasion in scope RIDES ALONG rather than competing: "would you change anything for
    # brunch specifically" is a change request that carries an occasion, and a taxonomy that
    # made them rivals would have to discard one of two things he plainly asked for.
    occasion_tail = (
        f" And he scoped it to {occasion} — the answer has to be about {occasion}, not about the outfit in general."
        if occasion
        else ""
    )
    if act == "doubt":
        return _doubt_lead(verdict, asked_last_turn) + occasion_tail
    if act == "focal_query" and focal:
        return _ACT_LEADS["focal_query"].format(focal=focal) + occasion_tail
    if act in ("change_request", "rejection"):
        return _ACT_LEADS[act] + occasion_tail
    if occasion:
        # No act of its own, but he named an event. The occasion still outranks the artifact
        # ranking — B2's failure was a photo turn judged against the profile default at the
        # exact moment the user had named the event.
        return (
            f"the occasion — he asked about {occasion} specifically, so lead with whether this "
            f"works for {occasion} and why."
        )
    sit = verdict.get("situation_block")
    sit = sit if isinstance(sit, dict) else {}
    vb = verdict.get("verdict_block")
    vb = vb if isinstance(vb, dict) else {}
    fb = verdict.get("fit_block")
    fb = fb if isinstance(fb, dict) else {}
    disposition = ((verdict.get("derived") or {}).get("disposition") or "").strip().lower()

    # 1. WEATHER. V6 will put thermal and precipitation on the situation block as named fields;
    #    until then there is nothing structured to read and this slot is deliberately dead rather
    #    than faked out of prose.
    if sit.get("thermal") in ("underdressed", "overdressed") or sit.get("precipitation") == "needs_cover":
        return "the weather — he will be cold or wet before he is underdressed, so it goes first"

    # 2. THE ROOM. An unresolved room outranks everything: there is no verdict to lead with.
    if disposition == "probe":
        hinges = _clean(sit.get("hinges_on"), 120) or "where he is going"
        return f"the question — the room is unresolved and it hinges on {hinges}"
    if _floor_dispositive(verdict):
        clash = _clean(sit.get("what_clashes"), _LINE_CAP) or "it is wrong for where he is going"
        return f"the occasion — {clash}"

    # 3. THE ROOM'S CLASH, when it has one. This is photo 8 H4: ROOM said shoes, coaching said
    #    shirt. A garment fix cannot outrank the reason the outfit is wrong for the room.
    clash = _clean(sit.get("what_clashes"), _LINE_CAP)
    if clash and sit.get("occasion_fit") in ("borderline", "off", "conditional"):
        return f"the occasion — {clash}"

    # 4. THE WORST BREAK. P5 will add `noticeability` and this becomes severity x noticeability;
    #    today severity alone, worst first, which is the order _breaks_lines already renders.
    breaks = [b for b in (vb.get("breaks") or []) if isinstance(b, dict) and _clean(b.get("what"), _BREAK_CAP)]
    breaks.sort(key=lambda b: _SEVERITY_ORDER.get(_clean(b.get("severity"), 10).lower(), 2))
    if breaks:
        return f"the garment — {_clean(breaks[0].get('what'), _BREAK_CAP)}"

    # 5. NOTHING IS BROKEN. Lead with what is carrying it; that is what a `yes` owes him (D7).
    carrying = _clean(vb.get("whats_carrying_it"), _LINE_CAP)
    if carrying:
        return f"what is working — {carrying}"
    recognition = _clean(fb.get("recognition"), _LINE_CAP)
    return f"what makes it his — {recognition}" if recognition else ""


LEAD_RULE = (
    "WHAT THIS TURN IS ABOUT — this was decided upstream and is not yours to re-rank:\n"
    "  {lead}\n"
    "Lead with THAT. Everything else in the read above is context you may draw on, not a menu of "
    "equally good openings — the ranking already weighed them. You still choose the WORDS, what to "
    "leave out, and whether it needs a question."
)


CHOOSE_RULE = (
    "HOW TO USE THE READ ABOVE — this part is YOURS:\n"
    "- START by asking what he actually wanted to know. If he asked something specific, ANSWER THAT "
    "out of the read above — the colour question is answered by the colour line, the 'will I be warm "
    "enough' question by the layering line — and only then, if it still fits, the fix. A fix "
    "delivered at a question it does not answer is a miss even when the fix is right.\n"
    # K11, THIRD SITE. Two other places handed the coaching model the words the phrase-suppression
    # tail forbids -- the advisor's own label, and this line. Same one-word correction, so the read,
    # the lead and this rule all say "what is working".
    "- Otherwise lead where the read leads: what is working when nothing is broken, the "
    "top-ranked fix when something is.\n"
    "- Voice ONE fix. Default to the top-ranked one — take a lower-ranked one ONLY if his words "
    "point straight at it.\n"
    "- You choose what to leave out. Most of the read above will not be said; that is correct.\n"
    "- THE REASON IS GIVEN TO YOU. If you say why, say the why above ('WHY, physically' for the "
    "garments, 'why that direction suits him' for the taste) in your own words. Do NOT compose a "
    "different reason because it scans better — a reason that sounds right and was not worked out is "
    "the one failure this whole read exists to prevent.\n"
    "- What you may NOT do: change the level, re-grade or re-rank anything, or say a fix, a fault "
    "or a strength that is not in the read above. The thinking is done — you are choosing and "
    "saying, not re-deciding.\n"
    # F8 — LENGTH BY EXAMPLE, NOT BY DIRECTIVE.
    #
    # The 30-word cap is prompt text in four places and is enforced nowhere in code. Two
    # rewriter-side levers were measured and rejected (`detect_density_overage` is
    # detection-only by an explicit decision record), and cutting injected content 34-60 percent
    # on 2026-06-03 did not shorten responses at all. That is what an instruction-shaped lever
    # failing looks like, and it is why the one untried lever is generation control.
    #
    # These are the shape, at the length. Each names TWO garments across TWO categories, which
    # is F6's grounding floor, and lands one judgment and one fix inside the cap — so the two
    # items ship together rather than F6's richness arriving as length.
    #
    # The first is Marcus's own reference line (board #3), verbatim, 19 words. The second is
    # run 6's scoped answer, which is the reference behaviour for a partial frame and is proof
    # that a scoped claim is short. The third is the decisive clean-yes the directness control
    # exists to protect.
    "\nTHE LENGTH AND THE SHAPE, BY EXAMPLE. These are complete answers, not openings:\n"
    "- The bomber is cropped at the waist and the chinos are wide — that is fighting. "
    "Switch to straight leg.\n"
    "- Didn't catch the shoes in that frame. Show me?\n"
    "- The overcoat and the grey knit under it are doing the work together. Nothing to change.\n"
    "Notice what each one does: names the pieces it is talking about, gives ONE judgment, stops. "
    "None of them lists, hedges, or explains a second idea."
)


def render_followup_context(
    verdict: dict | None,
    *,
    act: str = "",
    focal: str = "",
    occasion: str = "",
    asked_last_turn: bool = False,
) -> str:
    """(d2) board #478 Q1 — the held read, rendered for a FOLLOW-UP coaching turn.

    The gap this closes: the verdict is SESSION-LIVED, but chat handlers inject no verdict content at
    all. So on beat 3 — "why not?", "what about the shoes?" — the fork prompt is active and she has a
    full structured read sitting in session state, and she answers from nothing. That is not a
    weaker answer than the rating turn's; it is a DIFFERENT KIND of answer, because a model with no
    material and a question in front of it produces plausible material.

    Returns "" when there is nothing to hand over, so the caller appends nothing and the turn is
    exactly today's. Never raises — a follow-up must not die because an artifact was malformed.
    """
    block = render_advisor_block(verdict)
    if not block:
        return ""
    out = f"\n\nWHAT YOU ALREADY WORKED OUT ABOUT THE OUTFIT HE IS WEARING:\n{block}\n\n{FOLLOW_UP_RULE}\n"
    # W2 — THE FOLLOW-UP PATH NEEDED THIS MOST. Four of the six symptoms of the governing
    # defect happen HERE rather than on the rating beat: "and the shoes?", "what would you
    # change", "I'm not sure about it" and "let me try something else" are all follow-ups to
    # a read she already gave. FOLLOW_UP_RULE tells her to answer the one thing he asked —
    # and it is a prompt rule, and the baseline shows it losing, which is exactly the ground
    # `compute_lead` was created on for the rating beat. It goes LAST, at the highest-recency
    # position, the same placement C1 chose for the rating narrator and for the same reason.
    # ONLY WHEN HIS WORDS DEMAND SOMETHING. A follow-up with no act and no occasion gets NO
    # lead, exactly as before — because the artifact-derived ranking would name a garment fix
    # and push her to re-deliver the read, which is the one thing FOLLOW_UP_RULE two lines up
    # exists to stop. Caught in a smoke run: the first version emitted "the garment — the
    # chinos are wide" on a bare "why not?", turning a follow-up back into a rating beat.
    if not (act in _ACT_LEADS or act == "doubt" or occasion):
        return out
    from services.reasoner.config import EURA_COACHING_LEAD

    if not EURA_COACHING_LEAD:
        # Same gate the rating narrator uses. One flag, both paths — a lead that shipped on
        # one beat and not the other would be indistinguishable from the defect.
        return out
    lead = compute_lead(verdict, act=act, focal=focal, occasion=occasion, asked_last_turn=asked_last_turn)
    if lead:
        out = f"{out}\n{LEAD_RULE.format(lead=lead)}\n"
    return out
