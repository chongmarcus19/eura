"""Did the feed actually do what he asked?

Running Qwen against the mart produces transcripts of drops. Five drops is a
stack nobody reads — the same thing the onboarding scorecard says of transcripts.
The question worth asking after a run is narrower and answerable: of everything
the persona asked for, how much did the next drop honour?

That question only exists because of the mart's own contract — a soft signal
REPEATED becomes a hard avoid, a specific typed dislike is immediate. So the
thing to measure is not whether the feed changed, it is whether it changed IN THE
DIRECTION ASKED.

WHAT THIS IS NOT: a judgement of the products. It cannot tell you whether the
picks were tasteful, well priced, or real. It counts whether a stated preference
arrived in the next drop. A run can score 100% and still surface a feed of
garbage — for that, look at the cards.

THE CONTROL MATTERS MORE THAN THE SCORE. A feed that reshuffles heavily every
drop will honour signals by coincidence. `churn` is the baseline: how much of the
previous drop disappeared anyway. A high honour rate against high churn is not
evidence, and the render says so rather than leaving a reader to notice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Ask", "MartScorecard", "score_mart_run"]

_STOP = {"the", "a", "an", "and", "or", "of", "in", "with", "for"}


def _tokens(text: str) -> set[str]:
    """Words worth matching on — a title minus the noise that matches everything."""
    words = re.findall(r"[a-z0-9]+", (text or "").casefold())
    return {w for w in words if len(w) > 2 and w not in _STOP}


def _card_text(card: dict[str, Any]) -> str:
    keys = ("title", "name", "display_title", "product_title", "brand")
    return " ".join(str(card.get(k, "")) for k in keys if card.get(k))


def _present(needle: str, cards: list[dict[str, Any]]) -> bool:
    """Is anything like `needle` in this drop?

    Deliberately loose — a shared brand or garment word is enough. The mart is
    not expected to remove one exact SKU, it is expected to stop showing that
    KIND, and a strict title match would report success every time by never
    matching anything.
    """
    want = _tokens(needle)
    if not want:
        return False
    return any(want & _tokens(_card_text(c)) for c in cards)


def _ids(cards: list[dict[str, Any]]) -> set[str]:
    out = set()
    for c in cards:
        key = c.get("id") or c.get("url") or c.get("link") or _card_text(c)
        if key:
            out.add(str(key))
    return out


@dataclass
class Ask:
    """One thing the persona asked for, and what the next drop did about it."""

    turn: int
    kind: str
    subject: str
    honoured: bool | None = None
    why: str = ""

    def render(self) -> str:
        mark = {True: "OK  ", False: "MISS", None: "n/a "}[self.honoured]
        return (
            f"  [{mark}] turn {self.turn} {self.kind}: {self.subject[:58]} - {self.why}"
        )


@dataclass
class MartScorecard:
    asks: list[Ask] = field(default_factory=list)
    churn: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def judged(self) -> list[Ask]:
        return [a for a in self.asks if a.honoured is not None]

    @property
    def honoured(self) -> int:
        return sum(1 for a in self.judged if a.honoured)

    @property
    def rate(self) -> float | None:
        return (self.honoured / len(self.judged)) if self.judged else None

    @property
    def mean_churn(self) -> float | None:
        return (sum(self.churn) / len(self.churn)) if self.churn else None

    def render(self) -> str:
        lines = ["MART SCORECARD", ""]
        lines += [a.render() for a in self.asks]
        lines.append("")
        if self.rate is None:
            lines.append("  no ask could be judged - nothing to score")
        else:
            lines.append(
                f"  honoured {self.honoured}/{len(self.judged)} "
                f"({self.rate:.0%}) of judgeable asks"
            )
        if self.mean_churn is not None:
            lines.append(
                f"  drop churn (baseline) {self.mean_churn:.0%} - "
                "how much of each drop vanished anyway"
            )
            if self.rate is not None and self.mean_churn >= 0.6:
                lines.append(
                    "  CAUTION: churn is high, so an honoured signal may be "
                    "coincidence rather than the feed listening."
                )
        lines += [f"  note: {n}" for n in self.notes]
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asks": [a.__dict__ for a in self.asks],
            "judged": len(self.judged),
            "honoured": self.honoured,
            "rate": self.rate,
            "mean_churn": self.mean_churn,
            "notes": self.notes,
        }


def score_mart_run(run: Any) -> MartScorecard:
    """Score a MartRun (or its dict form) turn by turn.

    Each ask is judged against the NEXT drop, because that is the only drop it
    could have influenced. The final turn's ask is therefore unjudgeable, and is
    recorded as such rather than counted as a miss — scoring it either way would
    be inventing a result.
    """
    turns = run.turns if hasattr(run, "turns") else (run or {}).get("turns", [])
    rows = [t if isinstance(t, dict) else t.__dict__ for t in turns]
    card = MartScorecard()

    for i, t in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        reaction = t.get("reaction") or {}
        signal = reaction.get("signal", "")
        subject = reaction.get("card", "")
        feedback = reaction.get("feedback", "")

        if nxt is not None:
            before, after = _ids(t.get("cards") or []), _ids(nxt.get("cards") or [])
            if before:
                card.churn.append(len(before - after) / len(before))

        if not (signal or feedback):
            continue

        kind = signal or "feedback"
        subj = subject or feedback
        ask = Ask(turn=t.get("n", i + 1), kind=kind, subject=subj)

        if nxt is None:
            ask.why = "last turn - no drop followed it"
            card.asks.append(ask)
            continue

        after_cards = nxt.get("cards") or []
        if not after_cards:
            ask.why = "next drop had no cards"
            card.asks.append(ask)
            continue

        still_there = _present(subj, after_cards)
        if kind == "skip":
            # A4 (2026-08-21). A skip sends NO wire signal — there is no skip gesture
            # in the product, and inventing one would write rejections into the ledger
            # at a rate prod never produces. So there is nothing to honour: judging it
            # would score the feed against a preference the user never expressed.
            # Recorded, not counted, alongside the other unjudgeable cases.
            ask.why = "skip sends no signal - nothing to honour"
        elif kind == "less":
            ask.honoured = not still_there
            ask.why = "gone from the next drop" if ask.honoured else "still present"
        elif kind == "save":
            ask.honoured = still_there
            ask.why = "kept" if ask.honoured else "dropped despite save"
        elif kind == "more":
            ask.honoured = still_there
            ask.why = (
                "more like it present" if ask.honoured else "nothing like it returned"
            )
        elif len(_tokens(subj)) < 2:
            ask.why = "typed feedback too vague to check textually"
        else:
            ask.honoured = not still_there
            ask.why = (
                "what he named is gone"
                if ask.honoured
                else "what he named is still there"
            )
        card.asks.append(ask)

    if not card.asks:
        card.notes.append("the persona never asked for anything - nothing to score")
    card.notes.append(
        "Matching is textual: a shared brand or garment word counts as the same KIND. "
        "A miss is a starting point, not a verdict."
    )
    return card
