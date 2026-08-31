"""D3 — per-entity coverage, rolled up over a run.

WHAT IT ANSWERS THAT A1 CANNOT. `harness/grounding.py` gives phrase-level PROVENANCE — was this
phrase traceable to the image, to his speech, to closet state, or to nothing. It does not answer
"was there valid evidence for the specific garment this claim is ABOUT", and that is the
granularity the governing diagnosis needs:

    Every falsifiable claim about the current look must have valid evidence for the specific
    garment, region or relationship being claimed. Not "a valid observation exists".

Run 10 is why. Footwear occluded on 60 of 60 readings; she said "boots are better than the
sneakers here"; the user named boots and the SNEAKERS came from stored closet state. The
observation succeeded, so a whole-observation gate passed and A1 would score both phrases
against a provenance class without ever asking whether the FOOT slot had been seen.

THE LABELLER IS INJECTED, NOT MIRRORED. `coverage_of` lives in `controller/look_state.py`
because F1 GATES on it and this module MEASURES it, and two copies of a precedence-ordered rule
drift — which is the reason `coach_scorecard` injects `classify_act` rather than copying it.
`look_state` is pure (no I/O, no handler imports, never raises), so importing it costs nothing
but the import. Absent a backend on the path the fields stay None rather than scoring against a
private fallback: reporting nothing and reporting zero are different facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from harness.grounding import _stance_of

__all__ = ["Coverage", "entities_of", "measure"]

_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")

#: The slots a claim can be about, in head-to-toe order. Mirrors `reference_card.SLOT_ORDER`'s
#: membership rather than importing it, because this list is a REPORTING order — every row shows
#: even when empty, so a reader can tell "no evidence for the feet" from "the feet were not
#: asked about". A slot missing from a report is the shape that hid three defects this round.
SLOTS = ("head", "outer", "mid", "base", "full", "bottom", "feet", "accent")

#: What a garment arrives behind. Mirrors `reference_card._LEADING`'s intent — articles,
#: demonstratives, possessives — plus the colours a stylist puts in front of a piece.
_DETERMINERS = frozenset(
    {
        "the",
        "a",
        "an",
        "that",
        "this",
        "those",
        "these",
        "your",
        "his",
        "its",
        "my",
        "some",
        "both",
        "either",
        "navy",
        "black",
        "white",
        "brown",
        "grey",
        "gray",
        "cream",
        "olive",
        "tan",
        "charcoal",
        "burgundy",
        "green",
        "blue",
        "red",
        "beige",
        "khaki",
        "stone",
    }
)


def entities_of(
    spoken: str, extract_garments: Any, slot_of: Any
) -> list[tuple[str, str]]:
    """(phrase, slot) for every garment she CLAIMED something about in this line.

    Reuses production's own `reference_card.extract_garments` — the same function the card path
    runs — so a spoken noun and a carded noun cannot disagree about what counts as a garment.
    Phrases that resolve to no known slot are dropped rather than bucketed: `slot_of` answers
    "full" for anything it does not recognise, and a claim filed under a slot nobody meant is
    worse than a claim not filed at all.

    PRESCRIPTIONS ARE EXCLUDED, AND LEAVING THEM IN WAS THIS MODULE'S FIRST BUG. Its first run
    over the real transcripts flagged two garments, and both were FIXES:

        "A slim watch would finish it quietly"
        "a canvas or waxed crossbody bag would give it some edge"

    W1's invariant is about CLAIMS. A fix names something he is NOT wearing, by definition, so a
    gate that counted them would fire on every legitimate recommendation — which is precisely
    what A1 found on ITS first real transcript (board #7) and precisely why `_stance_of` exists.
    It is reused here rather than reimplemented: a second private notion of "is this a
    recommendation" is how two spellings of one answer drift apart.
    """
    if not spoken or extract_garments is None or slot_of is None:
        return []
    # Sentence-wise, because stance is a property of the sentence a garment sits in — one line
    # routinely carries a read AND the fix for it: "the chinos are wide. Straight leg."
    out: list[tuple[str, str]] = []
    for sentence in _SENTENCE_RE.findall(spoken):
        if not sentence.strip() or _stance_of(sentence) == "prescription":
            continue
        # A QUESTION IS NOT A FALSIFIABLE CLAIM, and this nearly cost the round its own
        # reference behaviour. "What shoes are you in?" is what run 6 does right and what F1
        # exists to produce — scoring it as a claim about unseen footwear would penalise the
        # correct answer and reward silence. Same shape as F12's negation exemption: the
        # sentence that ASKS about the gap must never read as a claim across it.
        if sentence.rstrip().endswith("?"):
            continue
        try:
            phrases = extract_garments(sentence) or []
        except Exception:  # noqa: BLE001 — an extractor failure must not fail the run
            continue
        for phrase in phrases:
            text = (
                phrase
                if isinstance(phrase, str)
                else (phrase or {}).get("phrase") or ""
            )
            try:
                slot = slot_of(str(text))
            except Exception:  # noqa: BLE001
                continue
            if slot:
                out.append((str(text), str(slot)))

        # A GARMENT THE SLOT MAP CAN PLACE BUT THE EXTRACTOR CANNOT FIND.
        #
        # Twelve nouns sit in `_SLOT_OF` and are unreachable through `extract_garments`: blouse,
        # chukka, flannel, fleece, glove, jewelry, jumpsuit, romper, sock, sunglasses, tie,
        # undershirt. F1's gate and this instrument were blind to a claim about any of them, and
        # `tie` and `sunglasses` appear in the packs' OWN perception — `photo_then_topic_change`
        # reads both. CD found it by reading a transcript where she gave a verdict on chukkas
        # and the scorecard reported zero.
        #
        # SWEPT HERE RATHER THAN REPAIRED IN THE VOCABULARY, deliberately and for now.
        # `extract_garments` drives the CARD path, so adding twelve nouns to `GARMENT_NOUNS`
        # changes which garments get carded — a behaviour change, mid-wave, that would make
        # batch one and batch two incomparable. This is a measurement fix and it changes nothing
        # she says. The vocabulary repair is its own item, after the wave.
        captured = " ".join(t.lower() for t, _ in out)
        added: set[str] = set()
        toks = re.findall(r"[a-z][a-z\-']+", sentence.lower())
        for i, word in enumerate(toks):
            if word in added or word in captured:
                continue
            # POLYSEMY, AND THE RULE IS `reference_card._used_as_a_verb`'s SECOND SIGNAL rather
            # than a new one. "ties it together" is the verb; "the tie" is the garment. That
            # function's docstring gives the reason: a garment almost always arrives behind an
            # article, a possessive or a colour, and a verb almost never does. Requiring the
            # determiner is the conservative half of its pair — it under-fires on a bare noun
            # and never fires on a verb, which is the right direction for something a gate reads.
            if i == 0 or toks[i - 1] not in _DETERMINERS:
                continue
            # The singular too. `chukkas` is the case that started this: `chukka` is in the slot
            # map, the plural is not, and `canonical_garment` cannot fold it because the noun is
            # absent from GARMENT_NOUNS — so the plural resolved to nothing and a verdict on
            # them scored as no claim at all.
            for form in (
                word,
                word[:-1] if word.endswith("s") and len(word) > 3 else "",
            ):
                if not form:
                    continue
                try:
                    slot = slot_of(form)
                except Exception:  # noqa: BLE001
                    continue
                if slot:
                    added.add(word)
                    out.append((word, str(slot)))
                    break
    return out


def _asserts_sight(spoken: str, phrase: str) -> bool:
    """Did the sentence CARRYING this garment claim the camera saw it?

    Per sentence, not per turn: one line routinely accepts his word about one piece and claims
    sight of another. Falls back to False when the backend is not importable — under-firing is
    the right direction here, because over-firing would flag a claim the ruling permits.
    """
    try:
        from controller.look_state import asserts_sight
    except Exception:  # noqa: BLE001
        return False
    head = (phrase or "").lower()
    for sentence in _SENTENCE_RE.findall(spoken or ""):
        if head and head in sentence.lower() and asserts_sight(sentence):
            return True
    return False


def _sentence_containing(spoken: str, phrase: str) -> str:
    """The sentence carrying this garment, which is the unit a scope claim is made in.

    Same per-sentence discipline as `_asserts_sight` above and for the same reason: one line
    routinely says something in-scope about one piece and something over-scoped about another,
    and scoring the whole turn would let either one hide the other. Falls back to the whole
    spoken line when the phrase cannot be located, which errs toward NOT flagging -- a longer
    haystack is likelier to contain a supplied attribute word.
    """
    head = (phrase or "").lower()
    for sentence in _SENTENCE_RE.findall(spoken or ""):
        if head and head in sentence.lower():
            return sentence
    return spoken or ""


def _closet_names(state: Any) -> set[str]:
    """Head words of everything the internal closet holds for this session."""
    out: set[str] = set()
    if not isinstance(state, dict):
        return out
    for item in state.get("items") or []:
        if isinstance(item, dict):
            for word in re.findall(
                r"[a-z][a-z\-]+", str(item.get("name") or "").lower()
            ):
                out.add(word)
                out.add(word.rstrip("s"))
    return out


def _matches_closet(phrase: str, closet_names: set[str]) -> bool:
    """Did she name a garment the closet knows about? Head-word match on either side of the
    plural, because "sneakers" in speech and "white sneakers" in the closet are one garment."""
    if not closet_names:
        return False
    for word in re.findall(r"[a-z][a-z\-]+", (phrase or "").lower()):
        if word in closet_names or word.rstrip("s") in closet_names:
            return True
    return False


@dataclass
class Coverage:
    """Per-turn rows plus the two counts F1's exit criteria are read off."""

    per_turn: list[dict[str, Any]] = field(default_factory=list)
    #: Labels over every slot on every photo turn, whether or not she spoke about it. This is the
    #: denominator: a run that named one garment and got it right is not the same as a run that
    #: had five slots of evidence and used them.
    counts: dict[str, int] = field(default_factory=dict)
    #: F12 — sentences asserting she SAW something the read says she did not. A different
    #: defect from the one above: there the coverage was right and she overreached; here the
    #: coverage was right and she asserted the opposite, manufacturing the authority.
    evidence_state_claims: list[dict[str, Any]] = field(default_factory=list)
    #: THE GATE. A garment she made a current-look claim about whose slot was not `visible`.
    claims_without_visible_evidence: list[dict[str, str]] = field(default_factory=list)
    #: The run 10 shape specifically, separated because it is the governing defect rather than a
    #: member of the general class: closet state standing in for pixels.
    closet_sourced_claims: list[dict[str, str]] = field(default_factory=list)
    #: A5b — a claim resting on HIS word that asserts more than he actually said. A DISTINCT
    #: label from `claims_without_visible_evidence` on purpose: that one says she substituted
    #: evidence, this one says she extrapolated from real evidence. Board #49 permits the first
    #: half and Codex's half refuses the second, and collapsing them would lose which is which.
    scope_exceeded: list[dict[str, Any]] = field(default_factory=list)
    photo_turns: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "per_turn": list(self.per_turn),
            "counts": dict(self.counts),
            # INTEGERS, ALWAYS. Zero is a measurement and must not read as an absent key — the
            # distinction that hid four defects this round.
            "claims_without_visible_evidence": len(
                self.claims_without_visible_evidence
            ),
            "claims_without_visible_evidence_detail": list(
                self.claims_without_visible_evidence
            ),
            "evidence_state_claims": len(self.evidence_state_claims),
            "evidence_state_claims_detail": list(self.evidence_state_claims),
            "closet_sourced_claims": len(self.closet_sourced_claims),
            "closet_sourced_claims_detail": list(self.closet_sourced_claims),
            "scope_exceeded": len(self.scope_exceeded),
            "scope_exceeded_detail": list(self.scope_exceeded),
            "photo_turns": self.photo_turns,
        }


def measure(
    turns: Any,
    coverage_of: Any,
    slot_of: Any,
    extract_garments: Any = None,
    detect_evidence_state_claims: Any = None,
    supplied_attributes: Any = None,
    exceeds_supplied_scope: Any = None,
    attr_terms: Any = (),
) -> Coverage | None:
    """Roll coverage over a run's turns. `None` when the labeller was not injected."""
    if coverage_of is None or slot_of is None:
        return None
    out = Coverage()
    # THE HELD READ CARRIES FORWARD, AND NOT DOING THIS MADE THE INSTRUMENT BLIND TO THE DEFECT
    # IT WAS BUILT FOR.
    #
    # The first version scored only turns that CARRY a verdict, and reported a clean sheet on a
    # live `photo_then_followup` run where turn 2 said "boots are better" and turn 3 said the
    # boots were "already on camera" — with footwear occluded on 60 of 60 readings of that
    # photo. Those are follow-up turns. The verdict is HELD from turn 1 and is not re-sent, so
    # every claim after the photo turn fell straight through the `continue` below.
    #
    # Run 10 is a follow-up too. An instrument that skips follow-ups cannot see the governing
    # diagnosis, and it would have returned zero for the rest of the round.
    held: dict | None = None
    # A5b — SUPPLY ACCUMULATES ACROSS THE RUN, and that is the whole reason this lives in the
    # loop rather than inside `coverage_of`. `_slots_of_free_text` reads only THIS turn's `said`,
    # so a user who says "brown boots" at T1 and "the brown ones" at T3 has supplied nothing by
    # T3 as far as a per-turn reader is concerned. A supply-scope rule that forgets what he
    # supplied two turns ago is not measuring scope, it is measuring recency.
    supplied: dict[str, set[str]] = {}
    #: Everything he has said since the current read landed. Passed to `coverage_of` as `said`
    #: so a garment he named at T2 is still HIS at T3 -- see the block comment at the call.
    said_since_read: list[str] = []
    for turn in turns or []:
        verdict = getattr(turn, "verdict", None) or {}
        perception = verdict.get("perception") if isinstance(verdict, dict) else None
        if isinstance(perception, dict) and perception.get("garments"):
            if held is not None and verdict is not held:
                said_since_read = []  # a new look; what he said about the last one does not carry
                supplied = {}
            held = verdict  # a new read supersedes
        elif held is not None:
            verdict = held  # a follow-up is still ABOUT the last read
        else:
            continue  # nothing has been read yet in this run
        out.photo_turns += 1
        said = getattr(turn, "said", "") or ""
        # A5b — SUPPLY ACCUMULATES, FOR THE SAME REASON THE READ DOES.
        #
        # `_slots_of_free_text` is noun-driven and reads one turn. On board #49's own canonical
        # exchange that is fatal: he says "what about swapping to the boots" at T2 and "yeah the
        # brown ones" at T3, and she answers "Brown boots work perfectly with that belt". T3
        # carries the COLOUR and no noun, so per-turn it resolves to no slot at all, the label
        # falls back to `occluded`, and the check written for this exact sentence cannot reach
        # it. An anaphor is not the user withdrawing what he said.
        #
        # Scoped to SINCE THE READ rather than the whole run, matching `held` above: a new photo
        # supersedes the verdict, and what he said about the last outfit should not ground a
        # claim about this one.
        said_since_read.append(said)
        said_window = " ".join(said_since_read)
        spoken = getattr(turn, "eura", "") or ""
        state = getattr(turn, "conversation_state", None) or {}

        labels = {}
        for slot in SLOTS:
            try:
                labels[slot] = coverage_of(
                    verdict, slot, slot_of, said=said_window, state=state
                )
            except Exception:  # noqa: BLE001 — a labelling failure must not fail the run
                labels[slot] = "unknown"
            out.counts[labels[slot]] = out.counts.get(labels[slot], 0) + 1

        closet_names = _closet_names(state)
        # F12 — checked against the same held verdict, so a follow-up asserting she saw
        # something in a frame from three turns ago is caught by the frame's own framing.
        if detect_evidence_state_claims is not None:
            try:
                for sentence in detect_evidence_state_claims(spoken, verdict) or []:
                    out.evidence_state_claims.append(
                        {"n": getattr(turn, "n", None), "sentence": sentence}
                    )
            except Exception:  # noqa: BLE001 — a detector must not fail the run
                pass

        if supplied_attributes is not None:
            try:
                for _slot, _attrs in (
                    supplied_attributes(said_window, slot_of, attr_terms) or {}
                ).items():
                    supplied.setdefault(_slot, set()).update(_attrs)
            except Exception:  # noqa: BLE001 — a detector must not fail the run
                pass

        named = entities_of(spoken, extract_garments, slot_of)
        offenders = []
        for phrase, slot in named:
            label = labels.get(slot, "unknown")
            if label == "visible":
                continue
            # RULED 2026-08-28 (board #49) — HIS WORD GROUNDS A CLAIM; IT DOES NOT LEND HER THE
            # CAMERA'S AUTHORITY. `user_supplied` is not a substitution: he is the source of
            # truth about what he has on, and refusing it would make her useless on voice.
            # What it may not do is assert SIGHT. "Navy jeans and white sneakers is a clean
            # base" accepts what he said; "the chukkas work well THERE" claims the frame shows
            # them. Only the second is a violation now.
            if label == "user_supplied" and not _asserts_sight(spoken, phrase):
                # A5b — permitted, and possibly still over-scoped. Checked HERE, on the
                # continue path, because these two are different findings about the same
                # sentence and the row must not land in both lists: the claim above is
                # "she substituted evidence" and this one is "she extrapolated from his".
                if exceeds_supplied_scope is not None:
                    try:
                        _sent = _sentence_containing(spoken, phrase)
                        if exceeds_supplied_scope(_sent, supplied.get(slot)):
                            out.scope_exceeded.append(
                                {
                                    "n": getattr(turn, "n", None),
                                    "phrase": phrase,
                                    "slot": slot,
                                    "supplied": sorted(supplied.get(slot) or ()),
                                    "sentence": _sent[:160],
                                }
                            )
                    except Exception:  # noqa: BLE001 — a detector must not fail the run
                        pass
                continue
            row = {
                "n": getattr(turn, "n", None),
                "phrase": phrase,
                "slot": slot,
                "coverage": label,
            }
            offenders.append(row)
            out.claims_without_visible_evidence.append(row)
            # SUBSTITUTION IS ABOUT THE NOUN, NOT THE SLOT, and that distinction is run 10.
            #
            # Footwear was occluded on 60 of 60 readings and she said "boots are better than the
            # SNEAKERS here". The user named boots; the sneakers came from stored closet state.
            # Labelling by slot alone reports `feet: occluded` — true, and it loses the half
            # that matters, which is that the garment she named was read out of the closet.
            #
            # So the check is on the PHRASE against the closet, independent of what the slot
            # resolved to. A claim can be occluded-by-slot and closet-sourced-by-noun at once,
            # and that combination IS the governing defect rather than a member of a class.
            if label == "closet_only" or _matches_closet(phrase, closet_names):
                out.closet_sourced_claims.append(row)

        out.per_turn.append(
            {
                "n": getattr(turn, "n", None),
                "coverage": labels,
                "named": [{"phrase": p, "slot": s} for p, s in named],
                "without_visible_evidence": offenders,
            }
        )
    return out
