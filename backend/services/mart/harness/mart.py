"""The Mart — the app's feed-page surface as ONE object holding user STATE.

Founder structure (MART_SURFACE_SPEC, board #194) + CD #200 (Marcus-directed, CANONICAL,
supersedes #195): the Mart is one object that owns the user's state and is the SHARED
CONTRACT both the harness and (later) the app render. The harness drives this object and
renders `snapshot()`; the frontend is a second client of the SAME object (consume the
JSON, POST signals back). Object-first so "bring it over to the app" = expose it via a
REST route + swap the state store, NOT a rewrite.

THE MART IS FEEDBACK-ONLY (CD #200) — it is NOT a search surface. Asks ("find me Doc
Martens") live in the COACHING session (which already ships shop_for_item), never here.
The mart is where Eura BRINGS things to you (the curated feed) and you SHAPE what she
brings. Four signals:

    1. TYPED FEEDBACK   apply_feedback(text)  — the ONLY text input. Broad direction
                        ("less streetwear, more old-money") AND specific card reactions
                        ("I don't like that jacket"). Utility voice; feed regens.
    2. EXPLICIT POSITIVE apply_signal("positive", ref) — like a card/look: strengthen
                        affinity + add to the SAVED COLLECTION; feed regens.
    3. EXPLICIT NEGATIVE apply_signal("negative", ref) — not-my-style: taste rejection;
                        feed regens.
    4. IMPLICIT INTEREST apply_signal("interest", ref) — a tap/open: weak aggregate
                        positive; accumulates, does NOT regen on its own.

Saved collection: explicit-positive items persist beyond the weekly feed cycle (latent
purchase intent). They leave on buy / out-of-stock / manual remove.

Two rules keep the object app-portable (the founder's object-first goal):
  - TRANSPORT-AGNOSTIC — no HTML/MCP/REST in here. Renderers wrap `snapshot()`.
  - PERSISTENCE-AGNOSTIC — state hydrates from `state=` and serializes via `snapshot()`,
    so the harness runs on the local sim dict and prod swaps in Marcus's DB
    (user_needs / taste ledger) behind the same contract.

The conservative-nudge mechanism (CD #195/#200): a local nudge LEDGER projected onto the
need_generator profile each regen — one soft signal, repeated signals compound to a hard
avoid. `need_generator` and the base persona are never mutated. See `effective_profile`.

LANE (CD #200): the mart owns the surface, the signal intake, the regen, and the LOCAL
sim state. Marcus owns the durable write-through (the coaching session's ask -> user_needs
lifecycle; feedback -> taste ledger). Those are seams, not built here.

DEFERRED to the cadence simulator (not this phase): no-repeat WEEKLY drops (a drop shows
new items; saved persist separately) and the weekly/dirty-flag cadence — both are drop-
level behaviour layered on top of this intake.

Every LLM/search seam is injectable so the whole loop runs fully offline in tests.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

Completer = Callable[[str], Awaitable[str]]

SIGNALS = ("positive", "negative", "interest")

# Conservative nudge: a broad `away` term (typed feedback "less streetwear") must be seen
# this many times before it promotes from a soft "less X" lean to a hard avoid (CD #195:
# "one comment is noted, repeated signals shift the approach"). An EXPLICIT negative
# (gesture) or a typed SPECIFIC dislike ("I don't like that jacket") is the stronger,
# deliberate signal and skips straight to a hard avoid.
PROMOTE_THRESHOLD = 2
# Implicit interest is the weakest signal — it only nudges once it's accumulated.
INTEREST_THRESHOLD = 2

# No-repeat window (CD #229 D1): an exact product shown in the last N drops is excluded from
# the next drop, then RESURFACES — versus the old exclude-forever set that STARVED the feed
# (board #227: the 8-week run froze at wk5, change_rate 1.0->0.0, zero new items). N=2 kills the
# repeat users notice (the same product two drops running) while keeping the catalog un-burned.
NO_REPEAT_WINDOW = 2


# ---------------------------------------------------------------------------
# Typed-feedback parse (LLM, injectable completer — offline-testable seam)
# ---------------------------------------------------------------------------


@dataclass
class Feedback:
    """A parsed typed-feedback message: taste leans + any specific dislikes."""

    toward: list[str] = field(default_factory=list)  # lean INTO (affinity)
    away: list[str] = field(default_factory=list)  # broad lean AWAY (soft, compounds)
    target_negative: list[str] = field(default_factory=list)  # specific dislike ("that jacket"/"not Nike")
    raw: dict[str, Any] = field(default_factory=dict)


def _feed_brands(feed: dict[str, Any] | None) -> list[str]:
    """Brand/source/look names visible in the current feed — context so a typed reaction
    ('I don't like that jacket') can resolve to a concrete target."""
    if not feed:
        return []
    names: list[str] = []
    for e in feed.get("feed", []) or []:
        if e.get("type") == "look":
            names.append(e.get("name"))
            for it in e.get("items", []) or []:
                names += [it.get("brand"), it.get("source")]
        else:
            names += [e.get("brand"), e.get("source")]
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        n = (n or "").strip()
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out[:20]


def build_feedback_prompt(message: str, *, feed_brands: list[str] | None = None) -> str:
    """Pure + deterministic given (message, feed_brands) — doubles as a cache key."""
    ctx = ""
    if feed_brands:
        ctx = (
            "\nBrands/items currently in the feed (resolve 'this'/'that one' to one of these): "
            f"{', '.join(feed_brands)}\n"
        )
    return (
        "You parse a user's TYPED FEEDBACK in Eura's mart. The mart shows a CURATED feed "
        "(Eura's proactive picks); the feedback box is how the user shapes it. The message is "
        "ALWAYS feedback (never a search request — that lives in the coaching session). Extract "
        "the taste direction.\n"
        f"{ctx}\n"
        "Return ONLY a JSON object:\n"
        '{"toward": [], "away": [], "target_negative": []}\n'
        '- toward: aesthetics/brands/colors to lean INTO ("more old-money", "love earth tones").\n'
        '- away: broad directions to lean AWAY from ("less streetwear", "too flashy") AND explicit '
        'brand-negative language ("stop showing me Nike", "not into Patagonia"). A soft dial-down of '
        "a direction OR a brand — NOT a specific item (a strongly on-taste piece can still surface).\n"
        '- target_negative: a SPECIFIC item or attribute rejected ("I don\'t like that jacket", '
        '"no logos") — the item/attribute named, NOT a whole brand.\n'
        "'less streetwear, more old-money' -> toward=['old-money'], away=['streetwear']. "
        "'stop showing me Nike' -> away=['Nike']. "
        "'I don't like that jacket' -> target_negative=['jacket'].\n\n"
        f'Message: "{message}"'
    )


async def _default_completer(prompt: str) -> str:
    from services.llm.task_completer import complete

    return await complete("intent_classification", prompt, max_tokens=250, temperature=0.1)


def _as_list(v: Any) -> list[str]:
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [v.strip()]
    return []


def _parse_obj(raw: str) -> Any:
    """Lenient JSON-object parse (handles ```json fences + array-wrapped). Returns the
    first object, or None."""
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.split("```", 2)[1] if s.count("```") >= 2 else s.strip("`")
        if s.lstrip().startswith("json"):
            s = s.lstrip()[4:]
    s = s.strip()
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            v = json.loads(s[start : end + 1])
        except json.JSONDecodeError:
            return None
    if isinstance(v, list):
        return v[0] if v and isinstance(v[0], dict) else None
    return v


async def classify_feedback(
    message: str, *, feed: dict[str, Any] | None = None, completer: Completer | None = None
) -> Feedback:
    """Parse typed feedback into taste leans. Injectable `completer` (default = the
    intent_classification model) so tests run offline. Any failure -> an empty Feedback
    (a no-op), so a bad parse never corrupts state."""
    fn = completer or _default_completer
    try:
        obj = _parse_obj(await fn(build_feedback_prompt(message, feed_brands=_feed_brands(feed))))
    except Exception as e:
        logger.warning(f"mart: feedback parse failed ({e}); no-op")
        return Feedback(raw={"error": str(e)})
    if not isinstance(obj, dict):
        return Feedback(raw={"unparsed": str(obj)[:200]})
    return Feedback(
        toward=_as_list(obj.get("toward")),
        away=_as_list(obj.get("away")),
        target_negative=_as_list(obj.get("target_negative")),
        raw=obj,
    )


# ---------------------------------------------------------------------------
# Feed delta (the loop's core; the rendered delta VIEW is a later phase)
# ---------------------------------------------------------------------------


def _entry_key(e: dict[str, Any]) -> tuple[str, ...]:
    if e.get("type") == "look":
        return ("look", str(e.get("look_id") or e.get("name") or ""))
    return ("item", (e.get("title") or "").strip().lower(), (e.get("source") or "").strip().lower())


def feed_delta(v0: dict[str, Any] | None, v1: dict[str, Any] | None) -> dict[str, Any]:
    """Pure v0 -> v1 diff over two blended feeds: kept / new / dropped / moved."""
    f0 = (v0 or {}).get("feed", []) or []
    f1 = (v1 or {}).get("feed", []) or []
    k0 = [_entry_key(e) for e in f0]
    k1 = [_entry_key(e) for e in f1]
    s0, s1 = set(k0), set(k1)
    kept = [k for k in k1 if k in s0]
    new = [k for k in k1 if k not in s0]
    dropped = [k for k in k0 if k not in s1]
    pos0 = {k: i for i, k in enumerate(k0)}
    pos1 = {k: i for i, k in enumerate(k1)}
    moved = [k for k in kept if pos0.get(k) != pos1.get(k)]
    return {
        "size_before": len(k0),
        "size_after": len(k1),
        "kept": len(kept),
        "new": len(new),
        "dropped": len(dropped),
        "moved": len(moved),
        "change_rate": round((len(new) + len(dropped)) / max(1, len(k0)), 4),
        "new_items": [list(k) for k in new],
        "dropped_items": [list(k) for k in dropped],
    }


# ---------------------------------------------------------------------------
# Utility-voice replies (deterministic templates — TEXT-ONLY, CD #200)
# ---------------------------------------------------------------------------


def _join(terms: list[str]) -> str:
    terms = [t for t in terms if t]
    if not terms:
        return ""
    if len(terms) == 1:
        return terms[0]
    return ", ".join(terms[:-1]) + " and " + terms[-1]


def _feedback_reply(toward: list[str], away: list[str]) -> str:
    bits = []
    if toward:
        bits.append(f"leaning more into {_join(toward)}")
    if away:
        bits.append(f"dialing back the {_join(away)}")
    return "Got it" + (f" — {_join(bits)}." if bits else ", noted.")


# ---------------------------------------------------------------------------
# The Mart object — the shared surface contract (harness + app)
# ---------------------------------------------------------------------------


def _dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        key = it.strip().lower()
        if it.strip() and key not in seen:
            seen.add(key)
            out.append(it.strip())
    return out


def _saved_key(payload: dict[str, Any]) -> tuple[str, str]:
    return (
        str(payload.get("title") or payload.get("name") or "").strip().lower(),
        str(payload.get("source") or payload.get("look_id") or "").strip().lower(),
    )


def _std_id(d: dict[str, Any]) -> tuple[str, str]:
    """Standalone item identity (title, source) — the L2 exclusion key (CD #229 D4). Matches
    feed_blend._identity and the sim's _item_id so the no-repeat window speaks one key across
    the surface, the blend, and the simulator."""
    return ((d.get("title") or "").strip().lower(), (d.get("source") or "").strip().lower())


def _std_shown_ids(feed: dict[str, Any] | None) -> set[tuple[str, str]]:
    """Standalone (non-look) item ids in a feed — the ONLY population the no-repeat window
    governs. Looks rotate on taste and their template may recur (CD #229 D2); they are never
    windowed. Ids missing a title or source are skipped (they can't be matched reliably)."""
    out: set[tuple[str, str]] = set()
    for e in (feed or {}).get("feed", []) or []:
        if e.get("type") == "look":
            continue
        k = _std_id(e)
        if k[0] and k[1]:
            out.add(k)
    return out


class Mart:
    """The feed-page surface: one object holding user STATE, exposing `.feed`, the four
    signal intakes, a saved collection, and `snapshot()` (the JSON contract both the
    harness report and the future app render). State layers OVER the base persona profile;
    `effective_profile()` projects it for the feed regen so `need_generator` and the base
    persona stay untouched."""

    def __init__(
        self,
        profile: dict[str, Any],
        *,
        looks: list[Any] | None = None,
        looks_count: int = 2,
        standalone_count: int = 7,
        budget_tier: str = "accessible",
        config: str = "brand_gate_filtered_sourced",  # CD #207 P0-A: mart feed sources graph-first
        with_taste: bool = True,
        grade_looks: bool = True,
        resolve_links: bool = False,
        no_repeat_window: int = NO_REPEAT_WINDOW,  # CD #229 D1: exclude last N drops, then resurface (0 = off)
        state: dict[str, Any] | None = None,  # hydrate from a prior snapshot (persistence seam)
        # injectable seams (offline tests / A-B) ----------------------------
        search_fn: Any = None,
        need_completer: Completer | None = None,
        grade_completer: Completer | None = None,
        feedback_completer: Completer | None = None,
        judge_fn: Any = None,
        link_resolver: Any = None,
        use_vision: bool = True,
        vision_fn: Any = None,
    ) -> None:
        self.profile = dict(profile)
        self.looks = list(looks or [])
        self.looks_count = looks_count
        self.standalone_count = standalone_count
        self.budget_tier = budget_tier
        self.config = config
        self.with_taste = with_taste
        self.grade_looks = grade_looks
        self.resolve_links = resolve_links
        self.no_repeat_window = no_repeat_window

        # injectable seams
        self.search_fn = search_fn
        self.need_completer = need_completer
        self.grade_completer = grade_completer
        self.feedback_completer = feedback_completer
        self.judge_fn = judge_fn
        self.link_resolver = link_resolver
        self.use_vision = use_vision
        self.vision_fn = vision_fn

        # --- local sim STATE the signals reshape (persistence-agnostic) -----
        self.toward: dict[str, int] = {}  # affinity (positive + feedback toward), weighted
        self.away: dict[str, int] = {}  # soft de-emphasis (feedback away) -> promotes at threshold
        self.hard_rejections: list[str] = []  # explicit/typed-specific negatives -> immediate avoid
        self.interest: dict[str, int] = {}  # implicit taps -> nudges once accumulated
        self.saved_collection: list[dict[str, Any]] = []  # explicit-positive items, persistent
        self.history: list[dict[str, Any]] = []  # interaction log (drives the activity panel)
        # no-repeat windowing (CD #229): per-drop standalone ids (the L2 window substrate) +
        # gesture-disliked item ids (TERMINAL excludes). Stored as [title, source] lists so they
        # round-trip through snapshot()/load_state as JSON. Liked terminals derive from saved.
        self.drops_shown: list[list[list[str]]] = []
        self.disliked_items: list[list[str]] = []

        self.feed: dict[str, Any] | None = None
        self.dirty: bool = True
        self.turn: int = 0
        if state:
            self.load_state(state)

    # -- persistence seam ---------------------------------------------------

    def load_state(self, state: dict[str, Any]) -> None:
        """Hydrate the reshape ledger + saved collection + the cadence state (feed/turn/dirty)
        from a prior snapshot — the persistence seam (harness: a dict; prod: Marcus's DB read).

        ONE consistent load key (CD #294 fix a): pass EITHER the serialized `ledger` sub-dict OR
        a full `snapshot()` — a full snapshot is unwrapped to its `ledger` here, so a caller never
        has to remember which shape hydrates. (The old lossy trap was hydrating from the `state`
        view, whose `away` is filtered below the promote threshold.)"""
        if isinstance(state.get("ledger"), dict):  # a full snapshot() was handed in — use its ledger
            state = state["ledger"]
        self.toward = dict(state.get("toward") or {})
        self.away = dict(state.get("away") or {})
        self.hard_rejections = list(state.get("hard_rejections") or [])
        self.interest = dict(state.get("interest") or {})
        self.saved_collection = list(state.get("saved") or [])
        self.history = list(state.get("history") or [])
        self.drops_shown = [[list(k) for k in d] for d in (state.get("drops_shown") or [])]
        self.disliked_items = [list(x) for x in (state.get("disliked_items") or [])]
        # CD #294 fix (a) — LOAD-BEARING: restore the feed + turn + dirty so REOPENING a persisted
        # user returns the EXACT drop they left on. Without this, `feed` hydrates to None and the
        # first `ensure_feed()` REGENERATES — which burns SerpAPI/LLM AND advances the no-repeat
        # window before the user has acted, silently corrupting every multi-session run. Absent keys
        # (a legacy ledger) fall back to the constructor defaults (feed=None, turn=0, dirty=True), so
        # this stays backward-compatible with pre-#294 snapshots.
        if "feed" in state:
            self.feed = state.get("feed")
        if "turn" in state:
            self.turn = int(state.get("turn") or 0)
        if "dirty" in state:
            self.dirty = bool(state.get("dirty"))

    # -- state projection ---------------------------------------------------

    def effective_profile(self) -> dict[str, Any]:
        """The base persona profile with the nudge ledger PROJECTED on top — the feed
        regen's input. CONSERVATIVE (CD #195/#200): `toward` -> preference; `away` is a
        soft "less X" lean until seen PROMOTE_THRESHOLD times, then a hard rejection; a
        hard rejection (explicit/typed-specific negative) is immediate; implicit interest
        nudges only once it reaches INTEREST_THRESHOLD. `need_generator` is never touched."""
        from services.fashion.color_vocab import is_color_term
        from services.mart.harness.brand_gate import _parse_taste

        prof = dict(self.profile)
        prefs = list(prof.get("preferences", []) or [])
        rej = list(prof.get("rejections", []) or [])
        color_prefs: list[str] = []

        # CD #223/#225 Part C: route a COLOR signal ('earth tones') to the color channel, not
        # the style-preference bucket where it dilutes the style lane (#173 orthogonal axes).
        # Style takes precedence — a term that resolves to a style tag is the lane, never a color.
        def _toward(term: str) -> None:
            (color_prefs if (not _parse_taste(str(term)) and is_color_term(term)) else prefs).append(term)

        for term in self.toward:
            _toward(term)
        for term, weight in self.away.items():
            rej.append(term) if weight >= PROMOTE_THRESHOLD else prefs.append(f"less {term}")
        for term in self.hard_rejections:
            rej.append(term)
        for term, count in self.interest.items():
            if count >= INTEREST_THRESHOLD:
                _toward(term)

        prof["preferences"] = _dedup(prefs)
        prof["rejections"] = _dedup(rej)
        if color_prefs:
            # Colors the user LIKED in-mart (toward/interest) are a PREFERENCE signal — route them
            # to the distinct `preferred_colors` axis, NOT `color_palette.best_colors` (which is the
            # selfie color ANALYSIS: what FLATTERS him). `need_generator._color_guidance` reads both
            # and renders them as separate labeled lines (eura-board #42->#43), so behavioral color
            # preferences no longer get laundered as an analysis result. Union with any onboarding
            # preferred_colors already on the base profile.
            prof["preferred_colors"] = _dedup(list(prof.get("preferred_colors") or []) + color_prefs)
        # CD #207 P0-C: structured signals for the SEARCH-side taste rerank (distinct from
        # the prompt projection above). `away` always DEMOTES (a dial-down, even once
        # promoted in the prompt — never a hard block here); only explicit rejections DROP;
        # `toward` (+ accumulated interest) BOOST + prefer the graph. need_generator stamps
        # these onto each Need's user_context so the engine's graph_prefer stage can read them.
        prof["mart_signals"] = self.mart_signals()
        return prof

    def mart_signals(self) -> dict[str, list[str]]:
        """The reshape ledger as the SEARCH-rerank contract (CD #207 P0-A/P0-C):
        toward = boost/graph-prefer, away = demote, drop = hard reject."""
        return {
            "toward": _dedup(list(self.toward) + [t for t, c in self.interest.items() if c >= INTEREST_THRESHOLD]),
            "away": _dedup(list(self.away)),
            "drop": _dedup(list(self.hard_rejections)),
        }

    def state_view(self) -> dict[str, Any]:
        """A legible snapshot of the reshape ledger (for the turn report + the delta)."""
        return {
            "toward": dict(self.toward),
            "away": {t: w for t, w in self.away.items() if w < PROMOTE_THRESHOLD},
            "rejected": [t for t, w in self.away.items() if w >= PROMOTE_THRESHOLD] + list(self.hard_rejections),
            "interest": dict(self.interest),
            "saved_count": len(self.saved_collection),
        }

    def snapshot(self) -> dict[str, Any]:
        """The surface as data — the CONTRACT the harness report AND the future app render.
        `state` round-trips through `load_state` (the persistence seam)."""
        return {
            "profile": self.profile,
            "effective_profile": self.effective_profile(),
            "state": self.state_view(),
            "dirty": self.dirty,
            "feed": self.feed,
            "saved": list(self.saved_collection),
            "history": list(self.history),
            # the serializable ledger (what prod persists / hydrates) — the ONE load key
            # `load_state` consumes. CD #294 fix (a): the feed + cadence state (turn/dirty)
            # travel WITH the ledger so a reopened session restores the exact drop the user
            # left on (no silent regen). `feed` is already plain JSON (blend entries are dicts).
            "ledger": {
                "toward": dict(self.toward),
                "away": dict(self.away),
                "hard_rejections": list(self.hard_rejections),
                "interest": dict(self.interest),
                "saved": list(self.saved_collection),
                "history": list(self.history),
                "drops_shown": [[list(k) for k in d] for d in self.drops_shown],
                "disliked_items": [list(x) for x in self.disliked_items],
                "feed": self.feed,
                "turn": self.turn,
                "dirty": self.dirty,
            },
        }

    # -- no-repeat windowing (CD #229) --------------------------------------

    def _terminal_excludes(self) -> set[tuple[str, str]]:
        """Liked (-> saved shelf) + disliked (gesture) items — TERMINAL, never re-shown in the
        feed (CD #229 cross-cut 2 + D3). They BYPASS the N-week window: a like leaves the churn
        for the shelf (and boosts the lane), a dislike is a 'no' we never re-surface for freshness."""
        out: set[tuple[str, str]] = set()
        for s in self.saved_collection:
            k = _std_id(s)
            if k[0] and k[1]:
                out.add(k)
        for x in self.disliked_items:
            if len(x) == 2 and x[0] and x[1]:
                out.add((x[0], x[1]))
        return out

    def exclusion_set(self) -> set[tuple[str, str]]:
        """Standalone items to keep OUT of the next drop: TERMINAL (liked/disliked, forever) +
        the last `no_repeat_window` drops' items (NEUTRAL, resurface after the window). CD #229
        D4: the L2 key is the exact product id (title, source); nothing coarser is windowed.
        `no_repeat_window=0` disables only the NEUTRAL window — terminal excludes always apply."""
        excl = self._terminal_excludes()
        n = self.no_repeat_window
        if n and self.drops_shown:
            for drop in self.drops_shown[-n:]:
                excl |= {(x[0], x[1]) for x in drop if len(x) == 2}
        return excl

    def _prior_drop_brands(self) -> set[str]:
        """Brands filling the CURRENT (about-to-be-replaced) drop's standalone slots — the soft
        brand-diversity nudge (CD #229 D4): don't fill the same need from the same brand two
        drops running when an on-taste alternative exists. Soft (a candidate reorder), never an
        exclusion — an alternative wins only if one exists."""
        out: set[str] = set()
        for e in (self.feed or {}).get("feed", []) or []:
            if e.get("type") == "look":
                continue
            b = (e.get("brand") or "").strip().lower()
            if b:
                out.add(b)
        return out

    def shown_total(self) -> int:
        """Distinct standalone items shown across ALL drops (the sim's coverage read)."""
        seen: set[tuple[str, str]] = set()
        for drop in self.drops_shown:
            seen |= {(x[0], x[1]) for x in drop if len(x) == 2}
        return len(seen)

    def _record_drop(self) -> None:
        """Log the just-built feed's standalone ids as one drop (the window substrate)."""
        self.drops_shown.append([list(k) for k in _std_shown_ids(self.feed)])

    # -- feed regen ---------------------------------------------------------

    async def regenerate(self, *, exclude: set[tuple[str, str]] | None = None) -> dict[str, Any]:
        """Rebuild `.feed` from the current (effective) state — pure passthrough to the on-main
        blend assembler with the Mart's seams, so the feed never diverges from `blended_feed`.

        No-repeat windowing (CD #229): the exclusion is computed from Mart STATE
        (`exclusion_set`) — the last N drops (neutral) plus terminal liked/disliked items — so
        the surface and the sim share ONE window definition and it moves to prod cadence (#182)
        with the object. L1 rotation (need persists, product rotates) happens down in
        `build_feed`, which skips excluded exact products and soft-demotes the prior drop's
        brands. `exclude=` is still accepted (merged in) for a caller that wants extra ids.
        Each rebuild RECORDS its shown ids as the next drop."""
        from services.mart.harness.feed_blend import build_blended_feed

        excl = self.exclusion_set()
        if exclude:
            excl |= {(x[0], x[1]) for x in exclude}
        soft_demote_brands = self._prior_drop_brands()
        self.feed = await build_blended_feed(
            self.effective_profile(),
            self.looks,
            looks_count=self.looks_count,
            standalone_count=self.standalone_count,
            budget_tier=self.budget_tier,
            config=self.config,
            grade_looks=self.grade_looks,
            with_taste=self.with_taste,
            resolve_links=self.resolve_links,
            exclude=excl,
            soft_demote_brands=soft_demote_brands,
            search_fn=self.search_fn,
            need_completer=self.need_completer,
            grade_completer=self.grade_completer,
            judge_fn=self.judge_fn,
            link_resolver=self.link_resolver,
            use_vision=self.use_vision,
            vision_fn=self.vision_fn,
        )
        self.dirty = False
        self._record_drop()
        return self.feed

    async def ensure_feed(self) -> dict[str, Any]:
        """Return the CURRENT feed, building one only if none exists yet (first load).

        CD #210/#212 cadence fix: `dirty` is a STATUS ("a drop is pending"), NOT a rebuild
        trigger. A stale-but-present feed is returned AS-IS — it must not silently rebuild
        on the next tap (that folded accumulated gestures in at a random moment and made the
        digest mutate while `regenerated` said false). Only an explicit rebuild —
        `apply_feedback` (the deliberate nudge), `commit_drop` (the weekly/manual drop), or a
        direct `regenerate()` — rebuilds the feed and clears `dirty`. Gestures only LOAD the
        next drop; those three FIRE it."""
        if self.feed is None:
            await self.regenerate()
        return self.feed  # type: ignore[return-value]

    # -- card resolution (a ref -> taste terms + a saved payload) -----------

    def _resolve_card(self, ref: Any) -> tuple[str, list[str], dict[str, Any] | None]:
        """Resolve a card/look reference against the current feed. A LOOK reacts as a UNIT
        (CD #200) -> its taste_lane is the term. An item -> its brand. An unresolved ref is
        treated as a raw brand/term so signals still work (e.g. 'not Nike')."""
        feed = (self.feed or {}).get("feed", []) or []
        key = ""
        if isinstance(ref, dict):
            key = str(ref.get("look_id") or ref.get("name") or ref.get("title") or ref.get("brand") or "")
        else:
            key = str(ref or "")
        kl = key.strip().lower()
        if not kl:
            return ("term", [], None)

        # exact match first (the frontend passes a precise card id/title), then a
        # forgiving substring pass (typed "that white sneaker", partial refs).
        for exact in (True, False):
            for e in feed:
                if e.get("type") == "look":
                    fields = [str(e.get("look_id") or "").lower(), str(e.get("name") or "").lower()]
                    if (kl in fields) if exact else any(f and (kl in f or f in kl) for f in fields):
                        terms = [t for t in [e.get("taste_lane"), e.get("palette")] if t]
                        return ("look", terms or [key], e)
                else:
                    fields = [
                        str(e.get("title") or "").lower(),
                        str(e.get("brand") or "").lower(),
                        str(e.get("source") or "").lower(),
                    ]
                    if (kl in fields) if exact else any(f and (kl in f or f in kl) for f in fields):
                        return ("item", [e.get("brand") or key], e)
        return ("term", [key], None)

    # -- signal intake (the four signals, CD #200) --------------------------

    async def apply_feedback(self, message: str, *, regen_now: bool = True) -> dict[str, Any]:
        """TYPED FEEDBACK (signal 1) — the only text input. Broad leans compound; a
        specific typed dislike is a hard avoid (matching the explicit-negative gesture)."""
        await self.ensure_feed()  # need the feed for brand context + a v0 for the delta
        self.turn += 1
        fb = await classify_feedback(message, feed=self.feed, completer=self.feedback_completer)
        for t in fb.toward:
            self.toward[t] = self.toward.get(t, 0) + 1
        for t in fb.away:
            self.away[t] = self.away.get(t, 0) + 1
        for t in fb.target_negative:
            self._add_hard_rejection(t)
        reply = _feedback_reply(fb.toward, fb.away + fb.target_negative)
        return await self._commit_turn(
            {"turn": self.turn, "kind": "feedback", "message": message, "reply": reply}, regen_now=regen_now
        )

    async def apply_signal(self, signal_type: str, ref: Any, *, regen_now: bool = False) -> dict[str, Any]:
        """A gesture signal on a card/look (CD #200, cadence reworked CD #207 P0-B). positive
        -> affinity + saved; negative -> rejection; interest -> weak aggregate. `ref` is a
        look_id / item title / brand (or a dict of those), resolved against the feed.

        CD #207 P0-B: card-level signals ACCUMULATE, they do NOT regen per-tap (default
        `regen_now=False`). The weekly-drop model is: the feed lands, the user swipes through
        accumulating signals, and ALL signals shape the NEXT drop — a mid-session regen on
        every tap makes the feed feel unstable and wastes good picks. State (affinity / saved /
        rejection) still lands IMMEDIATELY; only the rebuild is deferred to a batch
        `regenerate()` (the drop). Only TYPED feedback (the deliberate nudge) regens on the
        spot. Pass `regen_now=True` to force an immediate rebuild (e.g. a per-signal test)."""
        if signal_type not in SIGNALS:
            raise ValueError(f"signal_type must be one of {SIGNALS}, got {signal_type!r}")
        await self.ensure_feed()
        self.turn += 1
        _kind, terms, payload = self._resolve_card(ref)
        ref_label = _join(terms) or str(ref)

        if signal_type == "positive":
            # CD #229 cross-cut (2): a like ships BOTH halves — the BOOST (toward, so the feed
            # makes more-like-it) AND the REMOVAL (the item goes to the saved shelf and, via
            # `_terminal_excludes` reading `saved_collection`, leaves the feed churn so it isn't
            # re-suggested). Removal without the boost would just quiet the feed — backwards.
            for t in terms:
                self.toward[t] = self.toward.get(t, 0) + 1
            if payload is not None:
                self._add_saved(payload)
            reply = f"Saved — more {ref_label} like this." if terms else "Saved."
            return await self._commit_turn(
                {"turn": self.turn, "kind": "positive", "ref": ref_label, "reply": reply}, regen_now=regen_now
            )
        if signal_type == "negative":
            # CD #229 D3: a gesture on a card is an ITEM dislike -> hard-exclude the EXACT item
            # (terminal, bypasses the window), and it NEVER touches the brand — killing a brand
            # off one tap is the 'said no to one Nike tee, never shown Nike again' failure. A look
            # reacts as a UNIT -> soft-demote its lane; an unresolved ref -> soft-demote the term.
            # Brand-level negatives come ONLY from explicit typed language (routed to `away`).
            if _kind == "item" and payload is not None:
                self._add_disliked(payload)
                reply = "Got it — I won't show that one again."
            else:
                for t in terms:
                    self.away[t] = self.away.get(t, 0) + 1
                reply = f"Got it, easing off {ref_label}." if terms else "Got it."
            return await self._commit_turn(
                {"turn": self.turn, "kind": "negative", "ref": ref_label, "reply": reply}, regen_now=regen_now
            )
        # interest — passive, accumulate only, NO regen (CD #200: weakest signal). CD #207
        # P1-B: a tap signals the GARMENT CATEGORY (overcoat/outerwear), not the retailer —
        # the source is the least useful dimension. An item carries its category; a look
        # reacts as a UNIT (its taste_lane). Fall back to the resolved terms if no category.
        interest_terms = terms
        if _kind == "item" and payload and payload.get("category"):
            interest_terms = [str(payload["category"])]
        for t in interest_terms:
            self.interest[t] = self.interest.get(t, 0) + 1
        turn = {
            "turn": self.turn,
            "kind": "interest",
            "ref": _join(interest_terms) or ref_label,
            "reply": "",
            "changed": self.state_view(),
            "regenerated": False,
        }
        self.history.append(turn)
        return turn

    async def commit_drop(
        self, *, reply: str = "Here's your refreshed feed.", exclude: set[tuple[str, str]] | None = None
    ) -> dict[str, Any]:
        """The BATCH regen (CD #207 P0-B): fire ONE rebuild that folds in all the card
        signals accumulated since the last drop, and return a turn carrying the delta. This
        is the 'weekly drop' / 'finished shaping' trigger — the separate regen call that
        replaces the per-tap regen. A no-op-cheap fast path when nothing is dirty (the feed
        is already current) still returns an honest empty delta against itself."""
        await self.ensure_feed()  # make sure there's a v0 to diff against
        self.turn += 1
        v0 = self.feed
        await self.regenerate(exclude=exclude)
        turn = {
            "turn": self.turn,
            "kind": "drop",
            "reply": reply,
            "changed": self.state_view(),
            "delta": feed_delta(v0, self.feed),
            "feed": self.feed,
            "regenerated": True,
        }
        self.history.append(turn)
        return turn

    # -- saved collection ---------------------------------------------------

    def _add_saved(self, payload: dict[str, Any]) -> None:
        k = _saved_key(payload)
        if k != ("", "") and all(_saved_key(s) != k for s in self.saved_collection):
            self.saved_collection.append(payload)

    def remove_saved(self, ref: Any) -> bool:
        """Manual remove / fulfilled (bought) / delisted — items leave the saved
        collection (CD #200). Returns True if something was removed."""
        kl = str(ref.get("title") if isinstance(ref, dict) else ref or "").strip().lower()
        before = len(self.saved_collection)

        def _hit(s: dict[str, Any]) -> bool:
            # substring-forgiving, consistent with _resolve_card (a partial ref matches).
            fields = [
                str(s.get("title") or "").lower(),
                str(s.get("name") or "").lower(),
                str(s.get("brand") or "").lower(),
            ]
            return bool(kl) and any(f and (kl in f or f in kl) for f in fields)

        self.saved_collection = [s for s in self.saved_collection if not _hit(s)]
        return len(self.saved_collection) < before

    # -- internals ----------------------------------------------------------

    def _add_hard_rejection(self, term: str) -> None:
        if term and term.lower() not in {r.lower() for r in self.hard_rejections}:
            self.hard_rejections.append(term)

    def _add_disliked(self, payload: dict[str, Any]) -> None:
        """Record a gesture-disliked item as a TERMINAL exclude (CD #229 D3) — the exact
        (title, source), never the brand. No-op if the ref can't be pinned to a concrete item."""
        k = _std_id(payload)
        if k[0] and k[1] and [k[0], k[1]] not in self.disliked_items:
            self.disliked_items.append([k[0], k[1]])

    async def _commit_turn(self, turn: dict[str, Any], *, regen_now: bool) -> dict[str, Any]:
        """Shared tail for the regen-triggering signals (feedback/positive/negative):
        record what changed, mark dirty, and (harness) regen immediately with a delta.
        regen_now=False mirrors prod cadence (#182) — the feed dirties; the next drop
        rebuilds it."""
        turn["changed"] = self.state_view()
        self.dirty = True
        if regen_now:
            v0 = self.feed
            await self.regenerate()
            turn["delta"] = feed_delta(v0, self.feed)
            turn["feed"] = self.feed
            turn["regenerated"] = True
        else:
            turn["regenerated"] = False
        self.history.append(turn)
        return turn
