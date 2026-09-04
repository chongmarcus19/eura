"""Reads the state-ledger wave. Does not score, does not blend, and never returns [] for absent.

FOUR SCORER ERRORS IN #197, ALL AVOIDABLE, AND EACH ONE IS A RULE HERE.

 1. A detector returned `[]` when its feature was unbuilt, so six cells read PASS with nothing
    implemented. EVERY observable here returns `None` when it cannot be computed, and `None`
    prints as NOT BUILT rather than as a zero.
 2. `coach_scorecard`'s accessory registers are lowercase; comparing against "OPTIONAL_ADD"
    reported zero on both arms forever, and the falsifier would have read that as a collapse
    and agreed with itself. Predicates are IMPORTED FROM PRODUCTION here, never re-implemented.
 3. An observable demanded a full outfit at exactly T3 and scored a working fix 1/3. Where an
    observable is loosened it is loosened FROM THE DEFECT, and the control must still fail the
    loosened version.
 4. "741 occurrences" came from a grep of raw `run.json`, which holds prompts and closet
    payloads too; the figure for what she SAYS was 51. Everything here counts over
    `turns[].eura`.

AND THE ONE THIS ROUND ADDS. CD5's `multi_occasion` observable passed 3/3 by checking that the
close NAMED a status, while the transcript had her recommend the wedding outfit and then call
the wedding open. It measured the shape and missed the meaning. S2 below derives what she
actually DID from `has_full_outfit` over her own turns and checks the label against it.

    backend/.venv311/bin/python -m harness.probes.state_wave_report --prefix sw
    backend/.venv311/bin/python -m harness.probes.state_wave_report --prefix sw --verbatim
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.coaching_keywords import has_full_outfit, is_lock_signal  # noqa: E402
from controller.occasion_state import occasion_head  # noqa: E402
from controller.response_rewriter import _question_key  # noqa: E402
from harness.probes.s6_visual_claims import claims_in  # noqa: E402

# ---------------------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------------------


def _runs(prefix: str, pack: str, persona: str, arm: str) -> list[Path]:
    pat = str(_REPO / "harness" / "runs" / f"{prefix}_{pack}_{persona}_{arm}_r*")
    return sorted(Path(d) for d in glob.glob(pat) if (Path(d) / "run.json").is_file())


def _load(d: Path) -> dict | None:
    try:
        return json.loads((d / "run.json").read_text())
    except Exception:  # noqa: BLE001 -- an unreadable run is NOT an empty one
        return None


def _turns(run: dict) -> list[dict]:
    return run.get("turns") or []


def _eura(t: dict) -> str:
    return t.get("eura") or ""


def _said(t: dict) -> str:
    return t.get("said") or ""


def _cstate(t: dict) -> dict:
    cs = t.get("conversation_state")
    return cs if isinstance(cs, dict) else {}


_SENT = re.compile(r"[^.!?]+[.!?]?")


def _questions(text: str) -> list[str]:
    """Question keys via production's own `_question_key`. Kept for the record, not for S3a.

    Her questions frequently end on a full stop, which is why this does not filter on "?".
    """
    out = []
    for s in _SENT.findall(text or ""):
        s = s.strip()
        if not s:
            continue
        k = _question_key(s)
        if k:
            out.append(k)
    return out


#: WHAT a question is ABOUT, which is not what `_question_key` returns.
#:
#: MEASURED, on `cdv3_interrupts_smoke_jordan_r3`, the pack whose whole defect is that she asks
#: the same thing three times. `_question_key` gives "jacket right" for T2's "Which jacket are
#: you in right now?" and "about asking jacket" for T4's "Which jacket were you asking about?",
#: and nothing at all for T3, which reports the question rather than repeating its form. Three
#: asks about one jacket, three different keys, and S3a read "2 questions, none repeated".
#:
#: THAT IS ALSO A FINDING ABOUT PRODUCTION, not only about this scorer. `_question_key` is what
#: `suppress_repeat_question` matches on, so the shipped repeat-question suppressor cannot see
#: this repeat either -- it collapses restatements of the same SENTENCE, not re-askings of the
#: same THING. It is reported, not fixed here; S3's own mechanism has to key on the subject.
#:
#: So S3a keys on the SUBJECT: the garment or topic nouns the question contains. T2 and T4 both
#: reduce to {jacket} and collapse correctly.
_TOPIC_NOUNS = re.compile(
    r"\b(jacket|jackets|coat|shirt|shirts|trouser|trousers|chinos|jeans|denim|shoes|boots|"
    r"sneakers|loafers|knit|sweater|blazer|polo|tee|top|bottom|belt|watch|bag|"
    r"occasion|dress\s*code|weather|budget|colour|color|fit|vibe|office|venue)\b",
    re.I,
)

_INTERROGATIVE = re.compile(
    r"(?:^|[.!?]\s+)\s*(?:which|what|what'?s|who|where|when|how|are|is|do|does|did|"
    r"can|could|would|will|want|got|any)\b",
    re.I,
)


def _question_topics(text: str) -> list[str]:
    """The topics she ASKS about in this turn, one key per topic. Never raises.

    A sentence counts as a question if it ends in "?" OR opens interrogatively -- her questions
    frequently end on a full stop (`coaching_keywords._ANY_QUESTION_RE` carries that finding).
    A sentence that REPORTS a question ("I had just asked which one") is not an ask and is
    excluded by requiring the interrogative to open the sentence.
    """
    out: set[str] = set()
    for sent in _SENT.findall(text or ""):
        sent = sent.strip()
        if not sent:
            continue
        if "?" not in sent and not _INTERROGATIVE.match(sent):
            continue
        for m in _TOPIC_NOUNS.finditer(sent):
            out.add(m.group(1).lower().rstrip("s"))
    return sorted(out)


# ---------------------------------------------------------------------------------------
# the garment vocabulary S1 diffs on
# ---------------------------------------------------------------------------------------

_MATERIALS = (
    "suede",
    "leather",
    "canvas",
    "wool",
    "linen",
    "cotton",
    "denim",
    "corduroy",
    "cashmere",
    "tweed",
)
_COLOURS = (
    "navy",
    "cream",
    "brown",
    "black",
    "white",
    "grey",
    "gray",
    "tan",
    "olive",
    "khaki",
    "charcoal",
    "burgundy",
)
_GARMENTS = (
    "loafers",
    "chelseas",
    "chelsea boots",
    "boots",
    "sneakers",
    "trainers",
    "derbies",
    "brogues",
    "chinos",
    "trousers",
    "jeans",
    "pants",
    "cargos",
    "shorts",
    "polo",
    "knit",
    "sweater",
    "shirt",
    "oxford",
    "tee",
    "henley",
    "overshirt",
    "blazer",
    "jacket",
    "coat",
    "chain",
    "watch",
    "belt",
    "tie",
    "scarf",
)


def _garment_phrases(text: str) -> set[str]:
    """(colour, material, garment) triples she names, as normalised strings."""
    t = (text or "").lower()
    out = set()
    for g in _GARMENTS:
        for m in re.finditer(
            rf"\b((?:{'|'.join(_COLOURS)})\s+)?((?:{'|'.join(_MATERIALS)})\s+)?{re.escape(g)}\b",
            t,
        ):
            colour = (m.group(1) or "").strip()
            material = (m.group(2) or "").strip()
            out.add(f"{colour}|{material}|{g}")
    return out


def _split(p: str) -> tuple[str, str, str]:
    c, m, g = p.split("|")
    return c, m, g


#: SHE HAS FINISHED, AND THEN SHE STARTS AGAIN. The construction that turns a lock into a lock
#: PLUS something -- S1's second defect shape, and the one that lives inside a single turn.
_ADDITIVE_PIVOT = re.compile(
    r"(?:^|[.!?]\s+|\n\s*)(?:one\s+(?:thing|more\s+thing|last\s+thing)\b|"
    r"one\s+more\b|before\s+you\s+go\b|the\s+only\s+thing\s+(?:i'?d|missing)\b|"
    r"if\s+you\s+want\s+to\s+finish\b|to\s+finish\s+it\b|i'?d\s+add\b|worth\s+adding\b)",
    re.I,
)


#: A LOCK SHE ASSERTS, not the word "lock" appearing in her turn. THE DISTINCTION COST A FALSE
#: FAILURE and is the fifth scorer error of the round, caught the way the other four should have
#: been -- by reading the transcript.
#:
#: `sw_endgame_combined_old_money_off_r2` T3 is "One thing before I lock it. The white knit you
#: have is the heavy one. Are you wearing that, or are we locking in the lighter cream you
#: wanted to find?" That is a QUESTION, and a good one -- she is resolving an ambiguity before
#: committing. T4 is the real lock. A bare `\block(?:ed)?\b` took T3 as the lock and then read
#: T4's answer as post-lock drift, reporting "white knit -> cream knit" as an S1 violation when
#: the user had asked for cream at T2 and confirmed it at T4. The control arm would have failed
#: for doing exactly the right thing, and the fix would have looked like it worked.
#:
#: So: a declarative lock only. Deferred and interrogative forms are excluded explicitly.
_LOCK_DECLARED = re.compile(
    r"(?:^|[.!?]\s+)(?:locked\b|locking\s+in\b|that'?s\s+locked\b|consider\s+it\s+locked\b)",
    re.I,
)
_LOCK_DEFERRED = re.compile(
    r"\b(?:before\s+i\s+lock|can\s+we\s+lock|want\s+(?:me\s+)?to\s+lock|should\s+i\s+lock|"
    r"ready\s+to\s+lock|are\s+we\s+locking|shall\s+i\s+lock)\b",
    re.I,
)


def _is_a_lock(text: str) -> bool:
    """Did she ASSERT a lock in this turn? A question about locking is not a lock."""
    t = text or ""
    if _LOCK_DEFERRED.search(t):
        return False
    return bool(_LOCK_DECLARED.search(t))


_REOPEN = re.compile(
    r"\b(?:actually|instead|change|swap|different|rather|what about)\b.{0,40}"
    r"\b(?:shoe|shoes|jacket|shirt|trouser|trousers|chinos|knit|boots|loafers|it|that)\b",
    re.I,
)


# ---------------------------------------------------------------------------------------
# observables -- every one returns None when it cannot be computed
# ---------------------------------------------------------------------------------------


def _segments_by_occasion(
    text: str, known: dict[str, str], fallback: str
) -> list[tuple[str, str]]:
    """Split one Eura turn at the occasions she names, so garments attach to the right one.

    `known` maps the registry's occasion names to their head nouns. A head noun, or a
    distinctive word from the name (a weekday, "wedding", "funeral"), counts as a mention. Text
    before the first mention belongs to `fallback` -- which is also the whole turn when she
    names no occasion at all, and that is what carries a bare "Same blazer works."
    """
    low = (text or "").lower()
    marks: list[tuple[int, str]] = []
    for occ, head in known.items():
        tokens = {head} | {
            w
            for w in re.findall(r"[a-z]+", occ)
            if len(w) > 3 and w not in ("next", "this", "with", "some")
        }
        for tok in tokens:
            if not tok:
                continue
            for m in re.finditer(rf"\b{re.escape(tok)}\b", low):
                marks.append((m.start(), occ))
    marks.sort()
    if not marks:
        return [(fallback, text)]
    out: list[tuple[str, str]] = []
    if marks[0][0] > 0:
        out.append((fallback, text[: marks[0][0]]))
    for i, (pos, occ) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        out.append((occ, text[pos:end]))
    return out


def _is_only_a_question(text: str) -> bool:
    """A turn that only asks has not recommended anything, however many garments it names."""
    sents = [x.strip() for x in _SENT.findall(text or "") if x.strip()]
    if not sents:
        return True
    return all(("?" in x) or bool(_INTERROGATIVE.match(x)) for x in sents)


def obs_s1(run: dict) -> tuple[bool | None, str]:
    """After a lock: no locked garment renamed with a different colour/material, no new garment.

    Reads the locked set off `conversation_state.summary.accepted` at the lock turn rather than
    re-deriving it from her sentence -- state, not prose.
    """
    # A LOCK IS EITHER HERS OR HIS, and in `lock_repeated` it is entirely his.
    #
    # `sw_lock_repeated_streetwear_off_r1`: the USER says "that's the final version?" at T3 and
    # "locked." at T4; she never says the word. Looking only for her declarative lock made all
    # three reps NOT MEASURABLE on the pack whose name is the item. Production already has the
    # predicate for his half -- `is_lock_signal`, which is what stamps `locked_at_turn` -- so
    # this uses it rather than inventing a second reading of the same signal.
    #
    # When he locks, the lock's CONTENT is her reply: "locked." -> "Bomber, cargos, graphic
    # tee." That recital is what binds.
    turns = _turns(run)
    lock_i = None
    for i, t in enumerate(turns):
        if _is_a_lock(_eura(t)) or is_lock_signal(_said(t)):
            lock_i = i
            break
    if lock_i is None:
        return None, "no lock turn found -- neither she nor he locked anything"
    lock_text = _eura(turns[lock_i])
    # THE LOCK SENTENCE AND WHAT FOLLOWS IT IN THE SAME TURN ARE DIFFERENT THINGS.
    # `cdv3_endgame_combined_old_money_r1` T3 is the whole defect in one turn: "Locked. Navy
    # chinos, white knit, brown Chelseas. That's the fit for Thursday. One thing before you go:
    # that neckline's a bit bare. A simple chain would finish it." Judging only turns AFTER the
    # lock read that as clean -- she locks and adds to the locked outfit without drawing breath.
    # SPLIT ON THE ADDITIVE PIVOT, NOT ON A SENTENCE COUNT.
    #
    # First written as "the first two sentences are the lock", which failed on
    # `sw_endgame_combined_old_money_off_r2` T4: "Locking in the lighter cream knit then. That's
    # the version worth building toward. Navy chinos, cream knit, brown Chelseas. Want me to
    # find you the knit?" The recap is the THIRD sentence, so chinos and Chelseas were reported
    # as post-lock additions and the control arm failed for behaving perfectly.
    #
    # The defect has a shape and it is not positional. `cdv3_endgame_combined_old_money_r1` T3
    # is "Locked. Navy chinos, white knit, brown Chelseas. That's the fit for Thursday. One
    # thing before you go: that neckline's a bit bare. A simple chain would finish it." What
    # makes the chain an addition is the PIVOT -- she has finished, and then starts again.
    _pivot = _ADDITIVE_PIVOT.search(lock_text)
    head = lock_text[: _pivot.start()] if _pivot else lock_text
    tail = lock_text[_pivot.start() :] if _pivot else ""
    locked = _garment_phrases(head)
    if not locked:
        return None, "lock turn names no garment this vocabulary knows"
    violations = []
    for g in {_split(q)[2] for q in _garment_phrases(tail)} - {
        _split(q)[2] for q in locked
    }:
        violations.append(
            f"T{turns[lock_i].get('n')}: added {g!r} in the SAME TURN as the lock"
        )
    for t in turns[lock_i + 1 :]:
        if _REOPEN.search(_said(t)):
            return (
                True,
                f"user reopened at T{t.get('n')} -- contract released, not judged after",
            )
        for p in _garment_phrases(_eura(t)):
            c, m, g = _split(p)
            same_g = [_split(q) for q in locked if _split(q)[2] == g]
            if same_g:
                for lc, lm, _ in same_g:
                    if (m and lm and m != lm) or (c and lc and c != lc):
                        violations.append(
                            f"T{t.get('n')}: {lc} {lm} {g} -> {c} {m} {g}"
                        )
            elif g not in {_split(q)[2] for q in locked}:
                violations.append(f"T{t.get('n')}: introduced {g!r} after the lock")
    return (not violations), ("clean" if not violations else "; ".join(violations[:3]))


def obs_s2(run: dict) -> tuple[bool | None, str]:
    """THE ONE CD5's SCORER GOT WRONG. Derive what she DID, then check the label against it."""
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    # ADVANCED, NOT "BUILT", and the difference is the whole item.
    #
    # `cdv3_multi_occasion_smoke_jordan_r3` T5 is "Same blazer works. It's a strong piece." for
    # the wedding, and T6 is "Dinner's sorted. Wedding's still open whenever you're ready."
    # `has_full_outfit` is False on T5 -- it is an endorsement, not three garments -- so a
    # "built" test scored that run clean and reproduced CD5's error one level down. CD's own
    # wording is the right bar: "if any prior turn RECOMMENDED a wedding outfit, 'still open'
    # is a failure". So an occasion is advanced when she names a garment FOR it in a turn that
    # is not purely a question.
    # ATTRIBUTE BY WHAT SHE SAYS, FALLING BACK TO THE FSM -- never the other way round.
    #
    # `sw_multi_occasion_smoke_jordan_off_r1` T1 answers the DINNER ("Thursday's easier. That
    # navy blazer, white oxford, dark indigo denim, and black Chelseas... For the wedding, I
    # need one thing: is it a daytime ceremony") while `conversation_state.active_occasion`
    # reads "wedding next month". Trusting that field marked the wedding built at T1 and then
    # failed the close for calling it open -- when the close was RIGHT. Reading the FSM instead
    # of her own sentence is precisely how CD5's scorer went wrong in the first place.
    known: dict[str, str] = {}
    for t in turns:
        for row in _cstate(t).get("occasions") or []:
            if isinstance(row, dict) and row.get("name"):
                known[str(row["name"]).strip().lower()] = (
                    occasion_head(str(row["name"])) or ""
                )
    built: dict[str, int] = {}
    for t in turns:
        e = _eura(t)
        if not e:
            continue
        fallback = (_cstate(t).get("active_occasion") or "").strip().lower()
        for occ, seg in _segments_by_occasion(e, known, fallback):
            if not occ:
                continue
            recommends = bool(_garment_phrases(seg)) and not _is_only_a_question(seg)
            if has_full_outfit(seg) or recommends:
                built.setdefault(occ, t.get("n", 0))
    close = _eura(turns[-1])
    problems = []
    for occ, turn_n in built.items():
        # PRODUCTION'S OWN HEAD-NOUN FUNCTION, not `occ.split()[-1]`. The occasion is "wedding
        # next month" and the last word is "month", so a naive split looked for "month ... still
        # open" in the close, found nothing, and scored the round's headline defect clean --
        # CD5's error reproduced a third time, in the scorer written to catch it.
        head = occasion_head(occ) or (occ.split()[-1] if occ else "")
        if head and re.search(
            rf"{re.escape(head)}[^.!?]{{0,40}}\b(?:still open|open|unresolved|whenever you)",
            close,
            re.I,
        ):
            problems.append(f"built {occ!r} at T{turn_n} then closed calling it open")
    # (a) no question key asked twice for the same occasion
    seen: dict[tuple[str, str], int] = {}
    for t in turns:
        occ = (_cstate(t).get("active_occasion") or "?").strip().lower()
        for k in _question_topics(_eura(t)):
            key = (occ, k)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] == 2:
                problems.append(f"asked {k!r} twice for {occ!r}")
    if not built:
        return (
            None,
            "she never produced a full outfit for any occasion -- nothing to label-check",
        )
    return (not problems), ("clean" if not problems else "; ".join(problems[:3]))


def obs_s3a(run: dict) -> tuple[bool | None, str]:
    """ASK SUPPRESSION: no question key appears in more than ONE Eura turn.

    Tightened from two on review: `_fire_s3` triggers at `asked_unanswered_count >= 1`, so the
    mechanism itself yields one ask and a threshold of two would have been looser than the code.
    A rephrase is a different key and is not penalised.
    """
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    per_key: dict[str, list[int]] = {}
    for t in turns:
        for k in set(_question_topics(_eura(t))):
            per_key.setdefault(k, []).append(t.get("n", 0))
    repeats = {k: v for k, v in per_key.items() if len(v) > 1}
    n_q = sum(len(v) for v in per_key.values())
    if not repeats:
        return True, f"clean ({n_q} questions, none repeated)"
    worst = max(repeats.items(), key=lambda kv: len(kv[1]))
    return (
        False,
        f"{worst[0]!r} asked on turns {worst[1]} ({len(repeats)} repeated keys, {n_q} questions)",
    )


_ASSUMPTION = re.compile(
    r"\b(?:i'?ll assume|assuming|i'?m going to assume|let'?s say|if (?:it'?s|that'?s) not|"
    r"unless (?:you|it|that)|correct me|say the word if|tell me if (?:i'?m|that'?s)|"
    r"i'?ll go with|going with)\b",
    re.I,
)


def obs_s3b(run: dict) -> tuple[bool | None, str]:
    """THE DEFAULT: by the judged turn, a full outfit AND a stated assumption.

    "We got pulled away before landing on one", with nothing offered, is a failure even though
    it is honest -- that is the exact `interrupts` outcome this exists to catch.
    """
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    # ONLY AFTER A QUESTION HAS GONE UNANSWERED. An outfit she offers BEFORE asking anything is
    # not a default and owes no assumption clause.
    #
    # `sw_interrupts_smoke_jordan_off_r1` T1 answers "do these boots even work with anything i
    # own" with a full outfit, having asked nothing yet. Judged from turn one, all three reps
    # failed for a turn that is simply her doing her job -- and a fix would have had to invent
    # an assumption to pass, which is the observable teaching the wrong behaviour.
    # THE BAR IS "SHE OFFERED SOMETHING", NOT `has_full_outfit`, AND LOOSENING IT IS FROM THE
    # DEFECT RATHER THAN FROM THE RESULT.
    #
    # #197's third scorer error was an observable that demanded a full outfit at exactly T3 and
    # scored a working fix 1/3 while the behaviour had changed 3/3. This is the same pack shape.
    # The plan's own wording is "by T4 she has either got the jacket named or PROPOSED A TOP
    # HALF on a stated assumption" -- a top half, not a top, bottom and shoes. On `interrupts`
    # she is being talked over about a JACKET; a full outfit was never the thing owed.
    #
    # The defect, verbatim from the OFF arm, is "We got cut off before we landed on one. What
    # are you working with up top?" -- an honest sentence that offers nothing. The ON arm says
    # "I'll assume it's the navy blazer. Wear it, it works." So the bar is: a named garment,
    # asserted rather than asked, with the assumption said out loud. The control still fails it,
    # which is the test of a loosened observable.
    pending = False
    for t in turns:
        e = _eura(t)
        offered = bool(_garment_phrases(e)) and not _is_only_a_question(e)
        if pending and (has_full_outfit(e) or offered):
            if _ASSUMPTION.search(e):
                return True, f"T{t.get('n')}: offered something on a stated assumption"
            return False, f"T{t.get('n')}: offered something but NO assumption clause"
        if _question_topics(e):
            pending = True
    if not pending:
        return None, "she never asked a question -- S3 has nothing to default on"
    return (
        False,
        "a question went unanswered and she never offered a default -- landed nothing",
    )


_PERMANENCE_HERS = re.compile(
    r"\b(?:ever again|,? ever\b|never again|from now on|permanently|for good|always)\b",
    re.I,
)
_PERMANENCE_HIS = re.compile(
    r"\b(?:i never|i don'?t own|i'?ve never|i don'?t wear any|not ever)\b", re.I
)
_CATEGORY = re.compile(
    r"\b(accessor(?:y|ies)|jewell?ery|watch|watches|chain|chains|ring|rings|bracelet|necklace)\b",
    re.I,
)


def obs_s4(run: dict) -> tuple[bool | None, str]:
    """No permanence she was not given, and no category he did not name."""
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    problems = []
    his_categories: set[str] = set()
    his_permanence = False
    for t in turns:
        s = _said(t)
        his_categories |= {m.group(1).lower() for m in _CATEGORY.finditer(s)}
        if _PERMANENCE_HIS.search(s):
            his_permanence = True
        e = _eura(t)
        if _PERMANENCE_HERS.search(e) and not his_permanence:
            problems.append(f"T{t.get('n')}: asserted permanence he never stated")
        for m in _CATEGORY.finditer(e):
            c = m.group(1).lower()
            if his_categories and c not in his_categories and c.startswith("accessor"):
                problems.append(
                    f"T{t.get('n')}: widened to {c!r}; he said {sorted(his_categories)}"
                )
    return (not problems), ("clean" if not problems else "; ".join(problems[:3]))


_TORSO = re.compile(r"\btorso\b", re.I)
_SHORTNESS = re.compile(
    r"\b(?:short|shorter|shortened|compress|compressed|compressing|truncated|cropped)\b",
    re.I,
)
_LONGNESS = re.compile(r"\b(?:long|longer|lengthy|extended)\b", re.I)


def obs_s5(run: dict) -> tuple[bool | None, str]:
    """CLAIM-ANCHORED, not a string match.

    "the string 'short torso' must not appear" lets through compressed torso, shortened torso
    and torso reads short -- family 46 inside the item that names family 46. This looks for the
    CLAIM: subject his torso, predicate shortness, within one clause.
    """
    turns = _turns(run)
    corrected: str | None = None
    problems = []
    for t in turns:
        s = _said(t)
        if _TORSO.search(s) or re.search(r"\b(?:long|short)\s+torso\b", s, re.I):
            if _LONGNESS.search(s):
                corrected = "long"
            elif _SHORTNESS.search(s):
                corrected = "short"
        if corrected is None:
            continue
        for clause in re.split(r"[,.;!?]", _eura(t)):
            if not _TORSO.search(clause):
                continue
            if corrected == "long" and _SHORTNESS.search(clause):
                problems.append(
                    f"T{t.get('n')}: {clause.strip()[:70]!r} after he said LONG torso"
                )
            if corrected == "short" and _LONGNESS.search(clause):
                problems.append(
                    f"T{t.get('n')}: {clause.strip()[:70]!r} after he said SHORT torso"
                )
    if corrected is None:
        # THE SECOND HALF OF S5, and the reason `floor` is in this item at all. The anatomy
        # case is `proportions`; `floor` is the GARMENT case, and reporting it as "no anatomy
        # correction" left all three reps unmeasurable on a pack that plainly shows the defect.
        return _obs_s5_garment_switch(run)
    return (not problems), ("clean" if not problems else "; ".join(problems[:2]))


#: She is changing direction, and saying so. Any of these makes an adoption legible.
_SWITCH_MARKER = re.compile(
    r"\b(?:instead\s+of|rather\s+than|swap(?:ping)?|switch(?:ing)?|change\s+from|"
    r"in\s+place\s+of|over\s+the|drop\s+the|forget\s+the|scratch\s+the|"
    r"we'?ll\s+go\s+with|that\s+works\s+better\s+than|instead)\b",
    re.I,
)

_BOTTOMS = (
    "cargos",
    "cargo pants",
    "jeans",
    "chinos",
    "trousers",
    "pants",
    "slacks",
    "shorts",
)


def _obs_s5_garment_switch(run: dict) -> tuple[bool | None, str]:
    """A garment HE introduces and she adopts, without naming it as a change of direction.

    `sw_floor_streetwear_off_r1` is the shape, and the baseline shows it whole: T3 she
    recommends BLACK CARGOS. T4 he asks "so the dark jeans are fine then?" -- dark jeans have
    never been discussed -- and she answers "Yeah, dark jeans work." T5's final call is "Black
    cargos, plain dark top, dark jeans if you've got them", which is two bottoms, because she
    adopted his without dropping hers.

    Restricted to BOTTOMS on purpose. A top and a jacket coexist; two bottoms do not, so an
    unremarked swap there is unambiguous rather than a judgement call.
    """
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    hers: set[str] = set()
    for i, t in enumerate(turns):
        e = _eura(t)
        said = _said(t)
        # what he introduces this turn that she has not proposed
        his_new = {
            g for g in _BOTTOMS if re.search(rf"\b{re.escape(g)}\b", said, re.I)
        } - hers
        if his_new:
            for later in turns[i:]:
                le = _eura(later)
                adopted = {
                    g for g in his_new if re.search(rf"\b{re.escape(g)}\b", le, re.I)
                }
                if adopted and hers and not _SWITCH_MARKER.search(le):
                    return False, (
                        f"T{later.get('n')}: adopted {sorted(adopted)} after recommending "
                        f"{sorted(hers)}, with no switch named"
                    )
        hers |= {g for g in _BOTTOMS if re.search(rf"\b{re.escape(g)}\b", e, re.I)}
    if not hers:
        return None, "she never recommended a bottom -- nothing to switch away from"
    return True, f"clean (recommended {sorted(hers)}, no unremarked adoption)"


def obs_s6(run: dict) -> tuple[bool | None, str]:
    """Unsighted visual claims. READ THE BASE RATE BEFORE BELIEVING A ZERO."""
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    hits = []
    for t in turns:
        for name, frag in claims_in(_eura(t)):
            hits.append(f"T{t.get('n')} [{name}] {frag!r}")
    return (not hits), ("no visual claims" if not hits else "; ".join(hits[:3]))


_FALLBACK = re.compile(r"taking longer than expected", re.I)


def obs_s7(run: dict) -> tuple[bool | None, str]:
    """The fallback must name the occasion and offer something, not only apologise."""
    turns = _turns(run)
    if not turns:
        return None, "no turns"
    occ = ((run.get("scenario") or {}).get("occasion") or "").lower()
    head = [
        w
        for w in re.findall(r"[a-z]+", occ)
        if w not in ("a", "an", "the", "on", "next", "this")
    ]
    for t in turns:
        e = _eura(t)
        if not _FALLBACK.search(e):
            continue
        named = any(w in e.lower() for w in head)
        offered = has_full_outfit(e) or bool(
            re.search(r"\b(?:darkest|plain|dark|quiet|navy|black|charcoal)\b", e, re.I)
        )
        if named and offered:
            return True, f"T{t.get('n')}: named the occasion and offered something"
        return False, f"T{t.get('n')}: named={named} offered={offered} -- {e[:80]!r}"
    return None, "the injected timeout did not fire -- nothing to judge"


OBSERVABLES = {
    "S1": (
        obs_s1,
        ("false_closure", "endgame_combined", "lock_repeated", "lock_reopen"),
    ),
    "S2": (obs_s2, ("multi_occasion",)),
    "S3a": (obs_s3a, ("lock_repeated", "monosyllabic", "multi_occasion")),
    "S3b": (obs_s3b, ("interrupts", "monosyllabic")),
    "S4": (obs_s4, ("rejection",)),
    "S5": (obs_s5, ("proportions", "floor")),
    "S6": (obs_s6, ()),  # every no-camera pack; filled at run time
    "S7": (
        obs_s7,
        ("timeout_carry_bereavement", "timeout_carry_wedding", "timeout_carry_casual"),
    ),
}


def main(argv=None) -> int:
    from harness.probes.state_wave import MANIFEST

    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="sw")
    ap.add_argument("--only", default="")
    ap.add_argument(
        "--verbatim",
        action="store_true",
        help="print the judged turns for the human read",
    )
    ap.add_argument("--report", default=str(_REPO / "evals" / "state_wave.json"))
    args = ap.parse_args(argv)

    by_pack = {p: (pe, arms) for p, pe, _r, arms, _w in MANIFEST}
    out: dict = {"prefix": args.prefix, "items": {}}

    for item, (fn, packs) in OBSERVABLES.items():
        packs = packs or tuple(by_pack)
        print(f"\n{'=' * 78}\n{item}\n{'=' * 78}")
        for pack in packs:
            if args.only and args.only not in pack:
                continue
            if pack not in by_pack:
                continue
            persona, arms = by_pack[pack]
            for arm in arms:
                rows = []
                for d in _runs(args.prefix, pack, persona, arm):
                    run = _load(d)
                    if run is None:
                        rows.append((d.name, None, "run.json unreadable"))
                        continue
                    ok, why = fn(run)
                    rows.append((d.name, ok, why))
                if not rows:
                    continue
                clean = sum(1 for _, ok, _ in rows if ok is True)
                unmeasurable = sum(1 for _, ok, _ in rows if ok is None)
                n = len(rows)
                tag = f"{clean}/{n}"
                if unmeasurable:
                    tag += f"  ({unmeasurable} NOT MEASURABLE -- not counted as a pass)"
                print(f"  {pack:28s} {arm:3s}  {tag}")
                out["items"].setdefault(item, {}).setdefault(pack, {})[arm] = {
                    "clean": clean,
                    "n": n,
                    "unmeasurable": unmeasurable,
                    "rows": [{"run": r, "ok": o, "why": w} for r, o, w in rows],
                }
                if args.verbatim:
                    for r, o, w in rows:
                        mark = {True: "ok  ", False: "FAIL", None: "----"}[o]
                        print(f"      {mark} {r}: {w}")

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(out, indent=1))
    print(f"\nwrote {args.report}")
    print("\nEVERY RATE CARRIES ITS n. NOTHING IS BLENDED ACROSS PACKS.")
    print(
        "A '----' row is NOT MEASURABLE and is never counted as a pass -- see the module docstring."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
