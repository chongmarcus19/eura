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

from services.mart.harness.identity import collapse, normalize_key, product_identity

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
    """R3 Pass C (C3): one shared normalizer across every identity site — see `harness/identity`.

    THE DELICATE ONE. This key drives `feed_delta`, and therefore `change_rate`, whose 1.75 default
    is locked. Re-keying the other five sites and leaving this on `.strip().lower()` would move the
    number for a reason unrelated to behaviour and quietly break comparability with every prior
    measurement. Verified over the 11-drop Richard arc: 0 of 298 titles normalize differently, so
    change_rate is unchanged on real data."""
    if e.get("type") == "look":
        return ("look", str(e.get("look_id") or e.get("name") or ""))
    return ("item", *product_identity(e))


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


# Board #6 P1. A raw card ref used to reach the ledger verbatim — HTML entity, truncation and
# all — because an unresolvable ref is echoed straight into `terms`. A2.4 stops that at the
# source; this is the belt-and-braces guard, and it is correct under EVERY ruling on P1, which
# is why it lands first.
#
# The bound is 80, deliberately NOT a round 40. Scanning the sim logs for over-long ledger keys
# turned up 27 hits that were all ONE legitimate string — the look palette 'earthy / muted /
# warm — rust, faded olive, ecru, amber', 54 chars. A tighter bound would silently mangle real
# taste terms, which is a worse failure than the pollution it prevents: a truncated palette is
# still a plausible-looking key, so nothing would ever look wrong.
TERM_MAX_LEN = 80


def _match_key(s: Any) -> str:
    """Normalize a string for CARD MATCHING — board #12, the entity-decode defect.

    Applied to BOTH the incoming ref and every feed field it is compared against. Decoding only
    the incoming ref (the obvious one-liner) fixes encoded-ref vs clean-title and leaves
    clean-ref vs ENCODED-TITLE broken — and the feed pipeline demonstrably emits entity-encoded
    titles, which is where the Phase 1 contamination string came from. In an app the client
    sends back what it was rendered, so which side carries the encoding is arbitrary. Normalizing
    both closes all four combinations for the same cost.

    DELIBERATELY NOT `_clean_term`, and the two must not be merged. `_clean_term` truncates at
    TERM_MAX_LEN because it protects the LEDGER. A match key must NEVER truncate: two long titles
    sharing an 80-char prefix would collapse to one key and re-introduce the P2 mis-target class
    through the back door — the exact bug this resolver was rewritten to kill.

    R3 Pass C (C3): the normalization itself now lives in `harness/identity.normalize_key`, which
    the six identity sites also use — so the key that FINDS a card and the key that PINS it are the
    same transform by construction rather than by two copies staying in sync."""
    return normalize_key(s)


def _clean_term(term: Any) -> str:
    """Normalize one value on its way into `toward` / `away` / `interest` / `hard_rejections`.

    Decodes HTML entities, collapses whitespace, and bounds the length. Returns "" for anything
    that survives as empty — callers must skip those rather than store a blank key.

    `unescape` runs BEFORE the bound so the length is measured on what the term actually reads
    as, not on its encoded form ('&#39;' is 5 chars encoding 1).

    R3 Pass C (C3): shares `identity.collapse` with `_match_key` and stops there. Two differences
    from an identity key, both deliberate: it TRUNCATES at TERM_MAX_LEN (it protects the ledger, not
    a lookup) and it PRESERVES CASE (a ledger term is read back to the user — lowercasing would put
    "nike" in the activity panel)."""
    return collapse(term)[:TERM_MAX_LEN].strip()


def _clean_bucket(raw: Any) -> dict[str, int]:
    """Sanitize a counted ledger bucket coming back from persistence (board #6 P1, A2.2).

    Two keys can normalize to the SAME clean key (an escaped and an unescaped copy of one term),
    so counts are SUMMED rather than last-write-wins — dropping one would quietly lower a term
    that had already earned its weight, and summing is the only merge that preserves the
    'repeated signals compound' contract PROMOTE_THRESHOLD depends on."""
    out: dict[str, int] = {}
    for k, v in (raw or {}).items():
        t = _clean_term(k)
        if not t:
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            n = 1
        out[t] = out.get(t, 0) + n
    return out


def _clean_terms(raw: Any) -> list[str]:
    """Sanitize a list-shaped ledger (hard_rejections), preserving order and de-duping."""
    out: list[str] = []
    seen: set[str] = set()
    for x in raw or []:
        t = _clean_term(x)
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _signal_card(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """The signalled item's renderable record, carried ON the turn (board #6 P18).

    `apply_signal` already resolves the full payload and then threw it away, so a turn kept only
    `ref` — and `ref` is the item's BRAND, not its title. The activity panel could therefore only
    ever say "not my style: Nautica" for a gesture on a specific Nautica tee, which is why the
    P2 mis-targeting was invisible in every report: P2 and P18 were hiding each other.

    A COPY of just the renderable fields, not the payload itself — the turn is serialized into
    the snapshot, and holding the live feed entry would balloon the blob and alias state that
    later regens mutate."""
    if not payload:
        return None
    keys = ("title", "name", "brand", "price", "image_url", "product_url", "retailer_url", "source", "look_id")
    card = {k: payload[k] for k in keys if payload.get(k)}
    return card or None


def _saved_key(payload: dict[str, Any]) -> tuple[str, str]:
    return (
        str(payload.get("title") or payload.get("name") or "").strip().lower(),
        str(payload.get("source") or payload.get("look_id") or "").strip().lower(),
    )


def _std_id(d: dict[str, Any]) -> tuple[str, str]:
    """Standalone item identity (title, source) — the L2 exclusion key (CD #229 D4). Matches
    feed_blend._identity and the sim's _item_id so the no-repeat window speaks one key across
    the surface, the blend, and the simulator.

    R3 Pass C (C3): that claim is now enforced rather than asserted — all six sites delegate to
    `harness/identity.normalize_key`, which is also what `_match_key` uses. Before this, the card
    RESOLVER unescaped entities and collapsed whitespace while this, the thing that PINS the
    resolved card, did neither: a gesture could resolve and still fail to exclude."""
    return product_identity(d)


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
        # R3 Pass C (C5): the (brand, garment) families a dislike implies — a SOFT demote in
        # rotation, never an exclusion (Marcus R1). Separate from `disliked_items` because that
        # list's [title, source] shape is persisted and guarded on length.
        self.disliked_keys: list[list[str]] = []
        # board #6 P1 case (ii): gestures on a resolvable item that could not be keyed for
        # exclusion. Ruled "record nothing", so this is the only trace one leaves. Session-local
        # on purpose — it is a diagnostic, not state, and must never reach the feed.
        self.unpinnable_gestures: int = 0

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
        # Board #6 P1, A2.2: sanitize on READ as well as on write. A write-path-only guard leaves
        # any row written BEFORE it shipped feeding the search rerank forever, while looking
        # fixed — and `load_state` is an external-input boundary (prod hands it a DB blob), so it
        # has to defend itself regardless of what wrote the row. Defensive only today: measured 5
        # users carrying mart_state, ZERO with a non-empty ledger, so there is nothing to migrate.
        self.toward = _clean_bucket(state.get("toward"))
        self.away = _clean_bucket(state.get("away"))
        self.hard_rejections = _clean_terms(state.get("hard_rejections"))
        self.interest = _clean_bucket(state.get("interest"))
        self.saved_collection = list(state.get("saved") or [])
        self.history = list(state.get("history") or [])
        self.drops_shown = [[list(k) for k in d] for d in (state.get("drops_shown") or [])]
        self.disliked_items = [list(x) for x in (state.get("disliked_items") or [])]
        # Absent on any ledger written before C5 -> [] (the `or []` idiom every list bucket uses),
        # so a persisted blob hydrates without a migration.
        self.disliked_keys = [list(x) for x in (state.get("disliked_keys") or [])]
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

    # -- ledger writes ------------------------------------------------------

    def _bump(self, bucket: dict[str, int], term: Any) -> str:
        """The ONE way a term enters `toward` / `away` / `interest` (board #6 P1).

        Cleans via `_clean_term` and SKIPS anything that normalizes to empty rather than storing
        a blank key. Returns the key actually stored, or "" when nothing was — so a caller can
        build its reply from what landed instead of from what it hoped would land."""
        t = _clean_term(term)
        if not t:
            return ""
        bucket[t] = bucket.get(t, 0) + 1
        return t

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
        toward = boost/graph-prefer, away = demote, drop = hard reject.

        R3 Pass B (Step 14a) — a fourth key, `drop_exact`, carries the profile's DECLARED
        rejections, which were not previously represented here at all. This was a hole, not a
        refinement: the ledger buckets are all populated by in-mart gestures, so a rejection the
        user stated up front (Richard's profile literally reads
        `rejections: ["fast fashion", "trendy"]`) reached ONLY the need-generator AVOID prompt line
        and never the search path at all. The gate saw no away terms and no drop terms, so the
        Problem 7 acceptance criterion — "every rejection term resolves" — would have passed
        against an EMPTY ledger while the feed kept shipping the rejected thing.

        `drop_exact` is a SEPARATE key from `drop` because it is matched WORD-BOUNDED, while `drop`
        keeps its shipped substring semantics. That split is load-bearing, not tidiness: the roster
        declares rejections like "tight", and a substring test drops "Watertight Shell Jacket" on a
        persona who only ever said they dislike tight clothes.

        What a declared rejection then DOES — drop or demote — is decided at the point of use, not
        here: `_apply_taste_sourcing` drops a term that names a brand and demotes one that only
        resolves to a taste posture (CD board #7). This method just reports the ledger honestly.
        `_clean_term` normalizes on the way in, the same choke point the counted buckets use
        (board #6 P1)."""
        declared = [t for r in (self.profile.get("rejections") or []) if (t := _clean_term(r))]
        return {
            "toward": _dedup(list(self.toward) + [t for t, c in self.interest.items() if c >= INTEREST_THRESHOLD]),
            "away": _dedup(list(self.away)),
            "drop": _dedup(list(self.hard_rejections)),
            "drop_exact": _dedup(declared),
        }

    def state_view(self) -> dict[str, Any]:
        """A legible snapshot of the reshape ledger (for the turn report + the delta).

        `disliked` is the ITEM-level ledger (CD board id 2 / P1). It is a separate bucket from
        away/rejected on purpose — a card negative hard-excludes the exact product and never
        the brand (CD #229 D3) — but leaving it out of this view made a correct write look like
        a dropped one: the surface replied "I won't show that one again" while away and rejected
        both read empty. Rendered as "title | source" (the exclusion key) to stay legible."""
        return {
            "toward": dict(self.toward),
            "away": {t: w for t, w in self.away.items() if w < PROMOTE_THRESHOLD},
            "rejected": [t for t, w in self.away.items() if w >= PROMOTE_THRESHOLD] + list(self.hard_rejections),
            # len==2 guard mirrors _terminal_excludes — a hydrated ledger is external input.
            "disliked": [f"{x[0]} | {x[1]}" for x in self.disliked_items if len(x) == 2],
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
                "disliked_keys": [list(x) for x in self.disliked_keys],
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

    def demote_keys(self) -> set[tuple[str, str]]:
        """The `(brand, garment)` families the user has rejected an item from — R3 Pass C (C5),
        Problem 6, under Marcus R1 DEMOTE semantics.

        A dislike on one Nautica tee sinks other Nautica tees below fresh candidates; it does not
        drop them. Demote costs nothing when the pool is deep (the item sinks, another wins the
        slot) and nothing when the pool is thin (it still ships rather than the slot dying) — which
        is the property that matters given the measured pool-depth cliff (see `_rotate_picks`).
        Drop would have been cheap on the Nautica evidence (zero legitimate items removed across
        the arc) and expensive in general: `(taylor stitch, shirt)` covers six distinct titles in
        the corpus and `(todd snyder, shirt)` six more, so one dislike would have cost the user
        five shirts he never rejected.

        D3 is intact: this is never brand-level. `(nautica, tee)` says nothing about a Nautica
        sport coat, and the arc confirms the separation — the four tees all key `tee`, the Linen
        Deck Short keys `shorts`, the Brielle keys `coat`."""
        return {(x[0], x[1]) for x in self.disliked_keys if len(x) == 2 and x[0] and x[1]}

    def _prior_drop_brands(self) -> set[str]:
        """Brands filling the CURRENT (about-to-be-replaced) drop's standalone slots — the soft
        brand-diversity nudge (CD #229 D4): don't fill the same need from the same brand two
        drops running when an on-taste alternative exists. Soft (a candidate reorder), never an
        exclusion — an alternative wins only if one exists.

        Normalized with `normalize_key`, the SAME transform `_rotate_picks` applies to a candidate's
        brand before testing membership. This set is produced here and consumed there, so the two
        must agree: built with a bare `.strip().lower()`, an entity-encoded or double-spaced brand
        ("A&amp;F", "Taylor  Stitch") would land in the set in a form the candidate side can never
        match, and the demote would silently stop firing for exactly the brands whose names carry
        punctuation."""
        out: set[str] = set()
        for e in (self.feed or {}).get("feed", []) or []:
            if e.get("type") == "look":
                continue
            b = normalize_key(e.get("brand"))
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
            # CD Pass C (C5): (brand, garment) families the user rejected an item from — a SOFT
            # sink in rotation, never an exclusion (R1). Same channel shape as soft_demote_brands.
            demote_keys=self.demote_keys(),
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

    # Match strength, board #6 P2. Higher wins; the BEST across the whole feed wins, not the
    # first hit in feed order. Identity beats containment, and a title beats a brand at every
    # strength — a brand token is shared by every item of that brand, so it can only ever
    # identify a card by accident.
    _M_TITLE_EXACT = 100
    _M_ID_EXACT = 95  # look_id / look name
    _M_TITLE_SUB = 60
    _M_SOURCE_EXACT = 40
    _M_BRAND_EXACT = 20
    _M_SOURCE_SUB = 15
    _M_BRAND_SUB = 10

    @staticmethod
    def _match_score(kl: str, field: str, exact_w: int, sub_w: int) -> int:
        if not field:
            return 0
        if kl == field:
            return exact_w
        return sub_w if (kl in field or field in kl) else 0

    def _resolve_card(self, ref: Any) -> tuple[str, list[str], dict[str, Any] | None]:
        """Resolve a card/look reference against the current feed. A LOOK reacts as a UNIT
        (CD #200) -> its taste_lane is the term. An item -> its brand. An unresolved ref is
        treated as a raw brand/term so signals still work (e.g. 'not Nike').

        Board #6 P2 — SCORE-AND-RANK, not first-match-wins. The old resolver ran an exact pass
        then a forgiving substring pass, testing [title, brand, source] with `any()` inside each
        entry, so there was no field precedence at all and the winner was whichever entry came
        EARLIER IN FEED ORDER. The exact pass was fine; the substring pass matched `field in kl`
        on the BRAND, so "Nautica crew" hit the Nautica linen deck short sitting at a lower
        index. A user taps one card and a different card is silently rejected.

        This is not an edge case: a real card string essentially never equals the stored title
        verbatim, so the substring pass is the operative path in practice.

        Board #12: both the ref AND every feed field go through `_match_key`, so an
        entity-encoded string on either side still matches. Previously an encoded ref could
        never resolve — the gesture no-opped honestly (post-A2.4) but was silently lost.

        R3 Pass C (C4), two changes:

        (1) A ref carrying a real IDENTITY — `(title, source)` — short-circuits the whole
            score-and-rank pass. A caller that knows which card was tapped should not have its
            intent re-derived from a display string.

        (2) A STRING ref that TIES across several cards now resolves to NOTHING. The old
            strictly-greater rule kept the first card in feed order, which reads as deterministic
            and is actually a coin flip: replaying Richard's arc through this resolver, his four
            "Nautica" taps produced ONE tee exclusion and one sport-coat mis-target, because a bare
            brand ref scores identically against every card of that brand. That is the P2
            mis-target class surviving for brand-shaped refs. An ambiguous ref is now an honest
            no-op the activity panel shows, not a silent guess."""
        feed = (self.feed or {}).get("feed", []) or []

        # (1) Identity ref — exact, unambiguous, and the contract prod will inherit.
        if isinstance(ref, dict) and ref.get("title") and ref.get("source"):
            want = product_identity(ref)
            for e in feed:
                if e.get("type") != "look" and product_identity(e) == want:
                    return ("item", [e.get("brand") or ref.get("title")], e)
            return ("term", [str(ref.get("title"))], None)

        key = ""
        if isinstance(ref, dict):
            key = str(ref.get("look_id") or ref.get("name") or ref.get("title") or ref.get("brand") or "")
        else:
            key = str(ref or "")
        kl = _match_key(key)
        if not kl:
            return ("term", [], None)

        best: tuple[int, dict[str, Any] | None] = (0, None)
        ties = 0
        for e in feed:
            if e.get("type") == "look":
                score = max(
                    self._match_score(kl, _match_key(e.get("look_id")), self._M_ID_EXACT, self._M_TITLE_SUB),
                    self._match_score(kl, _match_key(e.get("name")), self._M_ID_EXACT, self._M_TITLE_SUB),
                )
            else:
                score = max(
                    self._match_score(kl, _match_key(e.get("title")), self._M_TITLE_EXACT, self._M_TITLE_SUB),
                    self._match_score(kl, _match_key(e.get("source")), self._M_SOURCE_EXACT, self._M_SOURCE_SUB),
                    self._match_score(kl, _match_key(e.get("brand")), self._M_BRAND_EXACT, self._M_BRAND_SUB),
                )
            if score > best[0]:
                best = (score, e)
                ties = 1
            elif score and score == best[0]:
                ties += 1

        e = best[1]
        if e is None:
            return ("term", [key], None)
        # (2) Ambiguous — the ref describes several cards equally well, so it identifies none of
        # them. Reported as unresolved rather than resolved-to-the-first.
        if ties > 1:
            logger.info("mart: ambiguous ref %r matched %d cards equally — resolving to nothing", key, ties)
            # A distinct KIND, not just "term": `payload is None` already routes this to the
            # unresolved branch, but the panel must be able to say WHICH kind of nothing happened —
            # "no such card" and "that named four cards" are different user-facing facts.
            return ("ambiguous", [key], None)
        if e.get("type") == "look":
            terms = [t for t in [e.get("taste_lane"), e.get("palette")] if t]
            return ("look", terms or [key], e)
        return ("item", [e.get("brand") or key], e)

    # -- signal intake (the four signals, CD #200) --------------------------

    async def apply_feedback(self, message: str, *, regen_now: bool = True) -> dict[str, Any]:
        """TYPED FEEDBACK (signal 1) — the only text input. Broad leans compound; a
        specific typed dislike is a hard avoid (matching the explicit-negative gesture)."""
        await self.ensure_feed()  # need the feed for brand context + a v0 for the delta
        self.turn += 1
        fb = await classify_feedback(message, feed=self.feed, completer=self.feedback_completer)
        for t in fb.toward:
            self._bump(self.toward, t)
        for t in fb.away:
            self._bump(self.away, t)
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

        # CASE (i), board #6 P1 — the ref matched NOTHING in the feed. Marcus's ruling, re-affirmed
        # by CD at board #10: record nothing, on ALL THREE signals.
        #
        # The old fallback echoed the raw ref into the ledger as if it were a taste term, so a
        # card string ("Levi&#39;s 501 Original Fit Jeans - Medium Stonewash - 32x3") became a
        # direction the feed generator was asked to steer by. An invented taste term is worse
        # than a lost gesture: it is unfalsifiable downstream and it compounds — two of them cross
        # PROMOTE_THRESHOLD into `rejected` and hard-kill a brand nobody rejected.
        #
        # The positive path was the worst of the three. It replied "Saved — more X like this" over
        # an EMPTY saved collection: the same lie as the negative's phantom suppression, but
        # nothing reads the saved shelf yet, so nobody caught it. This is also what the three
        # flags-on test_mart_surface failures were detecting all along.
        if payload is None:
            # R3 Pass C (C4): two different nothings. "No such card" is a miss; "that named several
            # cards equally" is an AMBIGUOUS ref, which used to silently resolve to whichever card
            # sat earliest in the feed. Both change no state, and the panel now says which.
            _amb = _kind == "ambiguous"
            miss = "That matched more than one card — tap the one you mean." if _amb else "I couldn't find that card."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": signal_type,
                    "ref": str(ref),
                    # HARNESS/DEBUG string, not coaching copy — this surfaces in the activity
                    # panel next to the existing utility replies, never on the voice path. The
                    # board's acceptance criterion requires it to be distinguishable from a real
                    # suppression, so it says what happened rather than papering over it.
                    "reply": "" if signal_type == "interest" else miss,
                    "unresolved": True,
                    # Named separately so a report can count mis-targets that WOULD have happened,
                    # which is the measurement 19.5 had to be reconstructed by hand to get.
                    **({"ambiguous": True} if _amb else {}),
                },
                regen_now=False,
                dirties=False,  # nothing changed, so nothing to rebuild
            )

        if signal_type == "positive":
            # CD #229 cross-cut (2): a like ships BOTH halves — the BOOST (toward, so the feed
            # makes more-like-it) AND the REMOVAL (the item goes to the saved shelf and, via
            # `_terminal_excludes` reading `saved_collection`, leaves the feed churn so it isn't
            # re-suggested). Removal without the boost would just quiet the feed — backwards.
            for t in terms:
                self._bump(self.toward, t)
            self._add_saved(payload)
            reply = f"Saved — more {ref_label} like this." if terms else "Saved."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "positive",
                    "ref": ref_label,
                    "reply": reply,
                    "card": _signal_card(payload),
                },
                regen_now=regen_now,
            )
        if signal_type == "negative":
            # CD #229 D3: a gesture on a card is an ITEM dislike -> hard-exclude the EXACT item
            # (terminal, bypasses the window), and it NEVER touches the brand — killing a brand
            # off one tap is the 'said no to one Nike tee, never shown Nike again' failure. A look
            # reacts as a UNIT -> soft-demote its lane; an unresolved ref -> soft-demote the term.
            # Brand-level negatives come ONLY from explicit typed language (routed to `away`).
            #
            # Claim the suppression ONLY if it actually landed. An item can't be pinned without
            # BOTH a title and a source (`_std_id` is the exclusion key) — CASE (ii). That path
            # now records nothing too (CD's ruling, board #10): a title-only fallback key would
            # be a second identity scheme colliding with the Problem 8 source-normalization work
            # in Pass D, and case (ii) has never been observed firing. `_note_unpinnable` makes a
            # first occurrence visible instead of silent, which is what makes the ruling cheap to
            # revisit if it ever does.
            if _kind == "item" and self._add_disliked(payload):
                reply = "Got it — I won't show that one again."
            elif _kind == "item":
                self._note_unpinnable(payload)
                reply = "I couldn't find that card."
            else:
                # A LOOK reacts as a UNIT (CD #200) -> soft-demote its lane. This is the ONLY
                # surviving path into `away` from a gesture, and it is a lane, never a brand:
                # killing a brand off one tap is the "said no to one Nike tee, never shown Nike
                # again" failure (CD #229 D3).
                for t in terms:
                    self._bump(self.away, t)
                reply = f"Got it, easing off {ref_label}." if terms else "Got it."
            return await self._commit_turn(
                {
                    "turn": self.turn,
                    "kind": "negative",
                    "ref": ref_label,
                    "reply": reply,
                    "card": _signal_card(payload),
                },
                regen_now=regen_now,
            )
        # interest — passive, accumulate only, NO regen (CD #200: weakest signal). CD #207
        # P1-B: a tap signals the GARMENT CATEGORY (overcoat/outerwear), not the retailer —
        # the source is the least useful dimension. An item carries its category; a look
        # reacts as a UNIT (its taste_lane). Fall back to the resolved terms if no category.
        interest_terms = terms
        if _kind == "item" and payload.get("category"):
            interest_terms = [str(payload["category"])]
        for t in interest_terms:
            self._bump(self.interest, t)
        turn = {
            "turn": self.turn,
            "kind": "interest",
            "ref": _join(interest_terms) or ref_label,
            "reply": "",
            "card": _signal_card(payload),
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
        kl = _match_key(ref.get("title") if isinstance(ref, dict) else ref)
        before = len(self.saved_collection)

        def _hit(s: dict[str, Any]) -> bool:
            # substring-forgiving, consistent with _resolve_card (a partial ref matches) — and
            # entity-normalized on both sides for the same reason (board #12): removing a saved
            # item by an encoded ref failed identically to resolving a card by one.
            fields = [_match_key(s.get("title")), _match_key(s.get("name")), _match_key(s.get("brand"))]
            return bool(kl) and any(f and (kl in f or f in kl) for f in fields)

        self.saved_collection = [s for s in self.saved_collection if not _hit(s)]
        return len(self.saved_collection) < before

    # -- internals ----------------------------------------------------------

    def _add_hard_rejection(self, term: str) -> None:
        # Cleaned on the same choke point as the counted buckets (board #6 P1) — hard_rejections
        # is a list, not a dict, but it is still a ledger the search rerank reads.
        t = _clean_term(term)
        if t and t.lower() not in {r.lower() for r in self.hard_rejections}:
            self.hard_rejections.append(t)

    def _note_unpinnable(self, payload: dict[str, Any]) -> None:
        """Record that a resolvable item could NOT be keyed for exclusion — board #6 P1 case (ii).

        The ruling is "record nothing", taken because case (ii) has never been observed: zero of
        188 standalone item keys on disk were missing a title or a source. But that count came
        from smoke logs, not the Phase 1 runs, so the evidence is thinner than it read — and this
        is the difference between a ruling we can revisit and a gesture that vanishes without
        trace. Counter + warning, so a FIRST occurrence surfaces.

        Deliberately not a ledger write: it must not influence the feed."""
        self.unpinnable_gestures += 1
        logger.warning(
            "mart: gesture on a resolvable item that cannot be keyed for exclusion "
            "(title=%r source=%r) — recorded nothing, board #6 P1 case (ii), count=%d",
            (payload or {}).get("title"),
            (payload or {}).get("source"),
            self.unpinnable_gestures,
        )

    def _demote_key(self, payload: dict[str, Any]) -> tuple[str, str]:
        """The `(brand, garment)` a disliked item implies — C5's variant-aware demote key.

        BOTH FIELDS ARE ITEM-INTRINSIC, and that is the whole design constraint. `garment` is
        computed from `canonical_garment(title)` HERE, deliberately NOT read off `payload["garment"]`
        — a blend feed entry carries a `garment` field, and since C2 that field may hold the
        `cat:<need.category>` fallback. `category` is the label of whichever NEED retrieved the
        item, so it can differ for the same product next drop. Keying on it would make the demote
        key fail to match ITSELF across drops — 19.3's cross-path identity instability re-entering
        through the one mechanism whose entire purpose is persistence.

        A title does not change across drops, so this key is stable. An item whose title carries no
        garment noun yields `(brand, "")`, which matches nothing: a no-op you can count, rather than
        a silent mismatch you cannot."""
        from services.mart.garment_vocab import canonical_garment

        return (
            normalize_key(payload.get("brand")),
            canonical_garment(str(payload.get("title") or "")),
        )

    def _add_disliked(self, payload: dict[str, Any]) -> bool:
        """Record a gesture-disliked item as a TERMINAL exclude (CD #229 D3) — the exact
        (title, source), never the brand. No-op if the ref can't be pinned to a concrete item.

        Returns whether the exclusion is IN FORCE — True when it landed now OR was already
        recorded (a second tap on the same card is still an honest "won't show that again"),
        False only when the ref has no complete (title, source) key, so the caller must not
        claim a suppression. The already-recorded case must NOT report False: routing a
        repeat tap into the away fallback would leak brand-level demotion out of two gestures
        on ONE card, which is exactly the D3 failure."""
        k = _std_id(payload)
        if not (k[0] and k[1]):
            return False
        if [k[0], k[1]] not in self.disliked_items:
            self.disliked_items.append([k[0], k[1]])
        # R3 Pass C (C5): the variant-aware demote key, in its OWN bucket. `disliked_items` rows are
        # persisted and guarded by `len(x) == 2` in both `_terminal_excludes` and `state_view`, so
        # widening them would break a hydrated ledger; a separate list hydrates to [] on a legacy
        # blob with no migration, exactly as `drops_shown` does.
        brand, garment = self._demote_key(payload)
        if brand and garment and [brand, garment] not in self.disliked_keys:
            self.disliked_keys.append([brand, garment])
        return True

    async def _commit_turn(self, turn: dict[str, Any], *, regen_now: bool, dirties: bool = True) -> dict[str, Any]:
        """Shared tail for the regen-triggering signals (feedback/positive/negative):
        record what changed, mark dirty, and (harness) regen immediately with a delta.
        regen_now=False mirrors prod cadence (#182) — the feed dirties; the next drop
        rebuilds it.

        `dirties=False` records the turn WITHOUT arming the next rebuild — for a gesture that
        changed no state (board #6 P1 case (i)). `regen_now=False` alone is not enough: it only
        defers the rebuild, so a no-op gesture would still make the next drop regenerate, burning
        a SerpAPI pull and advancing the no-repeat window on the strength of nothing."""
        turn["changed"] = self.state_view()
        if dirties:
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
