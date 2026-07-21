"""Sandbox — the PERSISTENT all-in-one Eura driver (CD #293 / #294).

Where the graded `Episode` tears down after ONE run (a reproducible eval), the Sandbox
PERSISTS so a user can leave and come back, evolved:

    show clothes -> capture -> coach -> feed -> react -> leave -> come back -> feed again

It is a SEPARATE thin driver over the SAME shared verbs (`services/mart/harness/mart_sim.py`
is the proof a 2nd driver over the `Mart` object works), NOT a no-teardown flag on `Episode`
— a persistence flag on the graded eval would break its reproducibility (CD #294 contract).

PERSISTENCE SPLIT (CD #294):
  - closet + taste live in the REAL DB (eura_mcp seeds them; `show` captures `source='seen'`
    rows; `coach` may write heard rows) — the durable product state.
  - the Mart ledger + feed snapshot live in LOCAL JSON per slug behind `StateStore` (DB later
    = a one-file swap).

THE FIVE VERBS (+ lifecycle):
  show(slug, images)        -> capture images into `closet_items` (the REAL ingest path); the
                               next feed will reflect them. Marks the persisted feed dirty.
  coach(slug, text)         -> one coaching turn via eura_mcp `send_message` (writes to the DB).
  feed(slug)                -> REBUILD the profile from the DB, fire a drop, return feed + delta.
  react(slug, signal, ref)  -> apply_signal / apply_feedback: writes the toward/away ledger
                               DIRECTLY (NO `mart_events` rollup — mirrors mart_sim). No regen;
                               the accumulated signals shape the NEXT `feed` drop.
  delta(slug)               -> the last drop's feed diff (read-only).
  create / reset / snapshot / list_users -> lifecycle.

CONTRACTS HELD (CD #294):
  - rebuild the profile from the DB BEFORE every drop — `Mart.profile` is FROZEN at construction,
    so a Mart built before `show` would never see the clothes just captured. `_load_mart` rebuilds
    it every call (`_rebuild_profile`), so a drop always reflects the live closet + taste.
  - the restored feed/turn/dirty (mart.py fix a) mean REOPENING a user returns the EXACT drop they
    left on — no silent regen that burns SerpAPI/LLM and advances the no-repeat window before the
    user acts. `feed(regen=False)` returns the persisted drop as-is.
  - RESET SYMMETRY (fix b): `reset` deletes the local store IN LOCKSTEP with the DB user, so there
    is never a split-brain (a live ledger for a user whose DB rows are gone).
  - frozen replay is wired from day one via the injectable mart search/judge seams (live wiring),
    so repeated pokes cost nothing.

Every external is an INJECTED seam, so the whole sandbox runs OFFLINE with the sim fakes
(`tests/sim_fakes.py`) + a fake search_fn/completers on the Mart (the mart_sim offline pattern).
`build_live_sandbox` (services/sim/harness/live.py) wires the real stack for the founder smoke.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import datetime
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from services.closet.profile import update_profile_from_images
from services.mart.harness.mart import NO_REPEAT_WINDOW, Mart
from services.sim.harness.capture import CaptureSession, capture_summary
from services.sim.harness.state_store import JsonStateStore, StateStore


def _now_iso() -> str:
    """Wall-clock stamp for the arc timeline (display only; `seq` drives ordering)."""
    return datetime.datetime.now().isoformat(timespec="seconds")


def _next_seq(meta: dict[str, Any]) -> int:
    """A monotonic per-user counter stamped on every timeline event (reaction / coaching turn /
    drop). Ordering the arc report by `seq` is bulletproof — no clock ties, no cross-source skew —
    where merging two append-only lists (mart.history + coaching_history) by wall-clock could
    reorder events that landed in the same second."""
    seq = int(meta.get("_seq") or 0) + 1
    meta["_seq"] = seq
    return seq


def _compact_effective_profile(mart: Mart) -> dict[str, Any]:
    """The taste profile Eura generated a drop UNDER — the preferences/rejections projected from
    the ledger plus the raw reshape state (toward/away/rejected). Snapshotted per drop so the
    report can show HOW the profile evolved even though `effective_profile()` only ever reflects
    the CURRENT ledger."""
    eff = mart.effective_profile()
    return {
        "taste_identity": eff.get("taste_identity"),
        "preferences": eff.get("preferences"),
        "rejections": eff.get("rejections"),
        "owns": eff.get("owns"),
        "color_palette": eff.get("color_palette"),
        "state": mart.state_view(),
    }


@dataclass
class Sandbox:
    """A persistent sandbox over the shared Mart + eura_mcp verbs. Seams are injected so the
    whole thing runs offline; `build_live_sandbox` wires the real stack."""

    # persistence seam (local JSON now, DB later)
    state_store: StateStore = field(default_factory=JsonStateStore)

    # lifecycle (slug-based — the eura_mcp tools resolve slug -> uuid internally)
    reset_fn: Callable[[str], Any] = None  # type: ignore[assignment]
    seed_fn: Callable[..., Any] = None  # type: ignore[assignment]
    send_fn: Callable[..., Awaitable[dict]] = None  # type: ignore[assignment]
    # session-end seam (board #27 divergence #3): distills + evicts the coaching controller at a
    # drop boundary so distilled_sessions accumulates across the arc. None -> skipped (offline).
    end_fn: Callable[..., Awaitable[dict]] | None = None

    # capture (uuid-scoped closet write path) + feed projection reader. `capture_deps` may be
    # injected directly (offline tests) OR left empty with `capture_deps_factory` set — the factory
    # builds the heavy CV seams (FASHN + FashionCLIP, ~100s) LAZILY on the first `show`, so the
    # non-capture verbs (create/feed/react/view/…) never pay the model load. This is what keeps the
    # MCP server responsive: an eager CV load on every tool call blows the client's tool timeout.
    capture_deps: dict[str, Any] = field(default_factory=dict)
    capture_deps_factory: Callable[[], dict[str, Any]] | None = None
    profile_reader: Any = None
    _capture_lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    # looks candidates for the blended feed (Look objects; [] -> standalone-only, handled honestly)
    looks: list[Any] | None = None

    # Mart config (mirrors mart_sim.init_sim defaults — cheap: no links, no vision unless wired)
    looks_count: int = 2
    standalone_count: int = 7
    budget_tier: str = "accessible"
    config: str = "brand_gate_filtered_sourced"
    with_taste: bool = False
    grade_looks: bool = False
    resolve_links: bool = False
    use_vision: bool = False
    no_repeat_window: int = NO_REPEAT_WINDOW

    # Mart LLM/search seams (frozen replay / offline fakes route through these)
    search_fn: Any = None
    need_completer: Any = None
    feedback_completer: Any = None
    grade_completer: Any = None
    judge_fn: Any = None
    link_resolver: Any = None
    vision_fn: Any = None

    # capture cap + slug->uuid resolver
    max_items: int = 5
    resolve_uuid: Callable[[str], str] | None = None

    # ----------------------------------------------------------------- helpers
    def _uuid(self, slug: str) -> str:
        if self.resolve_uuid is not None:
            return self.resolve_uuid(slug)
        from eura_mcp.profiles import slug_to_uuid  # lazy — pure uuid5, keep imports cheap

        return slug_to_uuid(slug)

    def _rebuild_profile(self, user_uuid: str) -> dict[str, Any]:
        """Rebuild the need-generator profile from LIVE DB state (pure projection, no CV). This
        is the 'rebuild the profile from the DB before every drop' contract — `Mart.profile` is
        frozen at construction, so this must run on every `_load_mart`."""
        return update_profile_from_images(user_uuid, [], reader=self.profile_reader)

    def _mart_kwargs(self) -> dict[str, Any]:
        return {
            "looks": self.looks,
            "looks_count": self.looks_count,
            "standalone_count": self.standalone_count,
            "budget_tier": self.budget_tier,
            "config": self.config,
            "with_taste": self.with_taste,
            "grade_looks": self.grade_looks,
            "resolve_links": self.resolve_links,
            "use_vision": self.use_vision,
            "no_repeat_window": self.no_repeat_window,
            "search_fn": self.search_fn,
            "need_completer": self.need_completer,
            "feedback_completer": self.feedback_completer,
            "grade_completer": self.grade_completer,
            "judge_fn": self.judge_fn,
            "link_resolver": self.link_resolver,
            "vision_fn": self.vision_fn,
        }

    def _load_mart(self, slug: str) -> tuple[Mart, dict[str, Any]]:
        """Construct a Mart from the FRESH DB profile + the persisted ledger. Returns (mart,
        payload) — `payload` is the existing store record (or {}) so metadata survives a save."""
        user_uuid = self._uuid(slug)
        profile = self._rebuild_profile(user_uuid)
        payload = self.state_store.load(slug) or {}
        ledger = payload.get("ledger")  # None on a brand-new user -> a fresh Mart
        mart = Mart(profile, state=ledger, **self._mart_kwargs())
        return mart, payload

    def _save_mart(
        self, slug: str, mart: Mart, payload: dict[str, Any], *, meta_update: dict[str, Any] | None = None
    ) -> None:
        """Persist the Mart's serializable ledger (feed + turn + dirty travel with it, mart.py
        fix a) plus merged sandbox metadata. `payload` is what `_load_mart` returned, so unrelated
        meta (persona, variant, last_delta) is preserved across saves."""
        meta = dict(payload.get("meta") or {})
        if meta_update:
            meta.update(meta_update)
        meta["turn"] = mart.turn
        self.state_store.save(slug, {"slug": slug, "ledger": mart.snapshot()["ledger"], "meta": meta})

    # ----------------------------------------------------------------- lifecycle
    def create(self, persona_or_slug: Any, **seed_kwargs: Any) -> dict[str, Any]:
        """Start (or restart) a sandbox user: reset DB + local store, then seed the DB base
        (taste/facts/heard). Pass a `SimPersona` (uses its slug + `seed_kwargs()`) or a raw slug
        + explicit seed kwargs (all-None = the blank base). Idempotent — safe to re-create."""
        slug, seed = self._resolve_seed(persona_or_slug, seed_kwargs)
        self.reset_fn(slug)  # clean DB slate
        self.state_store.delete(slug)  # ... and local, in lockstep (no stale ledger survives)
        self.seed_fn(slug, **seed)
        meta: dict[str, Any] = {}
        if hasattr(persona_or_slug, "persona_id"):
            meta = {"persona_id": persona_or_slug.persona_id, "variant": getattr(persona_or_slug, "variant", None)}
        # Snapshot the seed as Eura saw it at creation — the arc report's S1 "seed card" (the
        # starting line). Captured here because the DB seed (taste/facts/occasion) isn't otherwise
        # recoverable in the local store, and the occasion never reaches the Mart profile.
        meta["seed"] = {k: v for k, v in seed.items() if v is not None}
        # persist an empty record so list_users/snapshot see the user before the first feed
        self.state_store.save(slug, {"slug": slug, "ledger": None, "meta": meta})
        return {"slug": slug, "status": "created", "seeded": {k: v for k, v in seed.items() if v is not None}}

    @staticmethod
    def _resolve_seed(persona_or_slug: Any, seed_kwargs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if isinstance(persona_or_slug, str):
            return persona_or_slug, seed_kwargs
        slug = persona_or_slug.slug
        seed = persona_or_slug.seed_kwargs() if hasattr(persona_or_slug, "seed_kwargs") else {}
        seed.update(seed_kwargs)  # explicit overrides win
        return slug, seed

    def reset(self, slug: str) -> dict[str, Any]:
        """Tear a user down COMPLETELY — DB cascade + local store, in lockstep (CD #294 fix b).
        The binding condition: the local delete rides with the DB reset, or the store desyncs."""
        self.reset_fn(slug)
        removed = self.state_store.delete(slug)
        return {"slug": slug, "status": "reset", "local_store_removed": removed}

    def list_users(self) -> list[str]:
        return self.state_store.list_slugs()

    # ----------------------------------------------------------------- verbs
    def show(self, slug: str, images: list[Any]) -> dict[str, Any]:
        """SHOW clothes: capture each image through the REAL ingest path (writes `source='seen'`
        rows to `closet_items`). Marks the persisted feed dirty so the next `feed` reflects the
        new wardrobe. Returns per-image capture records + a summary (the same instrumentation the
        graded episode reports)."""
        user_uuid = self._uuid(slug)
        capture = CaptureSession(user_id=user_uuid, max_items=self.max_items, **self._ensure_capture_deps())
        records = self._run_capture(capture, images)
        self._mark_dirty(slug)
        return {
            "slug": slug,
            "captured": len(records),
            "summary": capture_summary(records),
            "records": [_capture_view(r) for r in records],
        }

    def _ensure_capture_deps(self) -> dict[str, Any]:
        """Return the capture seams, building them from `capture_deps_factory` on first use (the
        ~100s CV load) and memoizing. Thread-safe so a background prewarm and a `show` can't
        double-load. If `capture_deps` was injected directly (offline tests), the factory is unused."""
        if self.capture_deps or self.capture_deps_factory is None:
            return self.capture_deps
        with self._capture_lock:
            if not self.capture_deps:
                self.capture_deps = self.capture_deps_factory()
        return self.capture_deps

    def prewarm(self) -> None:
        """Eagerly build the CV seams (background-thread this at MCP startup so the first `show`
        doesn't pay the model load inside a tool call). Safe/no-op if already built or no factory."""
        self._ensure_capture_deps()

    @staticmethod
    def _run_capture(capture: CaptureSession, images: list[Any]) -> list[Any]:
        """Run the (blocking) capture. The real GPT-4V classify calls `asyncio.run()` INTERNALLY,
        which raises `RuntimeError: asyncio.run() cannot be called from a running event loop` when
        `show` is invoked from inside one — and it always is on the paths that matter (the CLI wraps
        commands in `asyncio.run`, the MCP server runs on an event loop, and callers drive the
        async verbs alongside it). So if a loop is running, run the capture in a worker THREAD (a
        fresh thread has no loop, so the classify's `asyncio.run()` works); otherwise run inline.
        `show` therefore stays a plain sync method, safe to call from any context."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return capture.ingest_all(images)  # no running loop — run inline
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(capture.ingest_all, images).result()

    def _mark_dirty(self, slug: str) -> None:
        """Flip the persisted feed's dirty flag without a Mart rebuild (avoids a redundant DB
        read on every `show`). No-op if the user has no ledger yet — the first `feed` builds fresh."""
        payload = self.state_store.load(slug)
        if payload and isinstance(payload.get("ledger"), dict):
            payload["ledger"]["dirty"] = True
            self.state_store.save(slug, payload)

    async def coach(self, slug: str, text: str, **send_kwargs: Any) -> dict[str, Any]:
        """One coaching turn through eura_mcp `send_message` (the real MiraController). Writes
        to the DB (heard items, session memory); the sandbox does not touch the Mart here. The
        next `feed` picks up anything coaching wrote. The turn is PERSISTED to coaching_history
        (the controller returns it; the sandbox just wasn't saving it — CD #305) so the arc report
        can interleave coaching with reactions + drops."""
        out = await self.send_fn(slug, text, **send_kwargs) or {}
        self._append_coaching(slug, text, out)
        return out

    def _append_coaching(self, slug: str, user_text: str, out: dict[str, Any]) -> None:
        """APPEND one coaching turn to the local store's coaching_history (read-modify-write on the
        payload meta — coach doesn't build a Mart). Best-effort: a persistence failure never breaks
        the coaching reply. An error turn (send_fn returned `{"error": ...}`) is skipped."""
        if not isinstance(out, dict) or out.get("error"):
            return
        try:
            payload = self.state_store.load(slug) or {"slug": slug, "ledger": None, "meta": {}}
            meta = payload.setdefault("meta", {})
            meta.setdefault("coaching_history", []).append(
                {
                    "seq": _next_seq(meta),
                    "ts": _now_iso(),
                    "user_text": user_text,
                    "response": out.get("response"),
                    "intent": out.get("intent"),
                    "knowledge_fired": out.get("knowledge_fired"),
                    "knowledge_count": out.get("knowledge_count"),
                    "latency_ms": out.get("latency_ms"),
                    "state_diff": out.get("state_diff"),
                    "build_loop": out.get("build_loop"),
                }
            )
            self.state_store.save(slug, payload)
        except Exception:  # persistence is a report nicety — never fail the coaching turn
            pass

    async def feed(self, slug: str, *, regen: bool = True) -> dict[str, Any]:
        """Build (or return) this user's feed. REBUILDS the profile from the DB first (the frozen-
        profile contract), so clothes shown + taste learned this session move the drop.

        - first ever call: builds the initial feed (regenerated).
        - `regen=True` (default): fires a DROP — folds in accumulated reactions + the newly-shown
          wardrobe, returns the v0->v1 delta.
        - `regen=False`: returns the PERSISTED drop as-is (mart.py fix a — no silent regen)."""
        mart, payload = self._load_mart(slug)
        first = mart.feed is None
        delta: dict[str, Any] | None = None
        # A drop ends the coaching session (arc_report.py: "a session ends when a drop fires").
        # Distill + evict the just-finished coaching controller BEFORE building the drop, so the
        # session lands in distilled_sessions (state_diff.sessions_added accumulates) and the drop
        # rebuilds from the freshly-distilled profile — mirroring prod, where a feed reflects prior
        # sessions' taste. Skipped on regen=False (no boundary) and when end_fn is unwired (offline).
        if (first or regen) and self.end_fn is not None:
            await self.end_fn(slug)
        if first:
            await mart.ensure_feed()
            regenerated = True
        elif regen:
            turn = await mart.commit_drop()
            delta = turn.get("delta")
            regenerated = True
        else:
            await mart.ensure_feed()  # restored feed -> returned as-is, no rebuild
            regenerated = False
        if regenerated:
            # Decorate the just-built feed with the brand-graph-register indicator (vouched /
            # retailer-as-brand / unknown) BEFORE snapshotting, so it persists on every item the
            # report reads (CD #307 build-time verify — the field isn't on the raw feed items).
            self._annotate_brand_match(mart.feed)
            meta = payload.setdefault("meta", {})
            seq = _next_seq(meta)
            # Stamp the drop turn commit_drop just appended so it interleaves with reactions +
            # coaching turns on the arc timeline (the first feed appends no history turn).
            if not first and mart.history:
                mart.history[-1].setdefault("seq", seq)
                mart.history[-1].setdefault("ts", _now_iso())
            # APPEND the drop to delta_history (stop discarding last_delta): the delta + the full
            # feed snapshot + the effective-profile snapshot Eura generated it under, so the arc
            # can be replayed drop-by-drop after the chat closes.
            meta.setdefault("delta_history", []).append(
                {
                    "seq": seq,
                    "ts": _now_iso(),
                    "turn": mart.turn,
                    "first": first,
                    "delta": delta,
                    "feed": mart.feed,
                    "effective_profile": _compact_effective_profile(mart),
                }
            )
        self._save_mart(slug, mart, payload, meta_update={"last_delta": delta} if regenerated else None)
        feed = mart.feed or {}
        return {
            "slug": slug,
            "regenerated": regenerated,
            "first": first,
            "size": feed.get("size"),
            "ratio": feed.get("ratio"),
            "looks_included": feed.get("looks_included"),
            "delta": delta,
            "feed": feed.get("feed"),
        }

    async def react(
        self, slug: str, signal: str | None = None, ref: Any = None, *, feedback: str | None = None
    ) -> dict[str, Any]:
        """React to the feed. Either a GESTURE (`signal` in positive/negative/interest on `ref`)
        or typed `feedback`. Writes the toward/away ledger DIRECTLY (no `mart_events`); the drop is
        DEFERRED — the accumulated signals shape the NEXT `feed`. Returns the reshape turn."""
        mart, payload = self._load_mart(slug)
        if feedback is not None:
            turn = await mart.apply_feedback(feedback, regen_now=False)
        elif signal is not None:
            turn = await mart.apply_signal(signal, ref, regen_now=False)
        else:
            raise ValueError("react: pass either `signal` (+ ref) or `feedback`")
        # Stamp the reaction turn mart just appended (seq + ts) so it orders correctly against
        # coaching turns + drops on the arc timeline (the report reads history from the ledger).
        meta = payload.setdefault("meta", {})
        seq = _next_seq(meta)
        if mart.history:
            mart.history[-1].setdefault("seq", seq)
            mart.history[-1].setdefault("ts", _now_iso())
        self._save_mart(slug, mart, payload)
        return {
            "slug": slug,
            "kind": turn.get("kind"),
            "reply": turn.get("reply"),
            "ref": turn.get("ref"),
            "changed": turn.get("changed"),
            "regenerated": turn.get("regenerated", False),
        }

    def delta(self, slug: str) -> dict[str, Any]:
        """The last drop's feed diff (read-only) — what changed the last time `feed` fired a drop.
        None until the user has had at least one drop-over-drop transition."""
        payload = self.state_store.load(slug) or {}
        return {"slug": slug, "delta": (payload.get("meta") or {}).get("last_delta")}

    def view(
        self,
        slug: str,
        *,
        bake_images: bool = False,
        fetch_fn: Any = None,
        write: bool = True,
        out_dir: Any = None,
    ) -> dict[str, Any]:
        """Render this user's PERSISTED feed as a human-viewable HTML picture-board (each look +
        the standalone pieces + the reaction/activity panel + saved shelf). Does NOT build a feed —
        if none exists yet, returns a note (call `feed` first) so viewing never costs a drop.

        `bake_images=True` fetches + inlines product images (network; live smoke). Offline/default:
        placeholder tiles, pure-string render. `write=True` writes the board to evals/sandbox/ and
        returns its path; `write=False` returns the HTML string (for tests / an artifact)."""
        from services.sim.harness.render import _default_fetch, render_feed_html, write_feed_report
        from services.sim.harness.render import bake_images as _bake

        mart, payload = self._load_mart(slug)
        if mart.feed is None:
            return {"slug": slug, "html": None, "note": "no feed yet — call feed() first"}
        if bake_images:
            fetch = fetch_fn or _default_fetch()
            feed = mart.feed
            _bake(feed.get("items") or [], fetch)
            for le in feed.get("looks") or []:
                _bake(le.get("items") or [], fetch)
        meta = payload.get("meta") or {}
        html = render_feed_html(
            mart.feed,
            who=meta.get("persona_id") or slug,
            variant=meta.get("variant"),
            taste=mart.profile.get("taste_identity"),
            owns=mart.profile.get("owns"),
            history=mart.history,
            saved=mart.saved_collection,
        )
        out: dict[str, Any] = {
            "slug": slug,
            "size": (mart.feed or {}).get("size"),
            "ratio": (mart.feed or {}).get("ratio"),
        }
        if write:
            out["path"] = write_feed_report(html, slug, out_dir=out_dir)
        else:
            out["html"] = html
        return out

    # ----------------------------------------------------------------- arc report
    # NB: NOT annotated — a plain class attribute so the dataclass doesn't treat it as a field;
    # the graph-backed classifier is memoized onto the instance on first use (or injected in tests).
    _brand_classifier = None

    def _annotate_brand_match(self, feed: dict[str, Any] | None) -> None:
        """Stamp each feed item (standalone + look-internal) with `brand_graph_match` (vouched /
        retailer-as-brand / unknown), in place. Lazily builds a graph-backed classifier once and
        memoizes on the instance; a graph-load failure degrades to no-op (the report shows the
        indicator as 'unknown' rather than crashing). Injectable via `_brand_classifier` for tests."""
        if feed is None:
            return
        from services.sim.harness.arc_report import annotate_brand_match, default_brand_classifier

        if self._brand_classifier is None:
            self._brand_classifier = default_brand_classifier()
        annotate_brand_match(feed, self._brand_classifier)

    def arc_report(
        self,
        slug: str,
        *,
        bake_images: bool = True,
        fetch_fn: Any = None,
        write: bool = True,
        out_dir: Any = None,
    ) -> dict[str, Any]:
        """Assemble this user's full evolution arc into a self-contained HTML report + a compact
        text digest. PURE READ over the persisted store (delta_history / coaching_history / the
        ledger history) — it NEVER re-runs a feed, so the CD #307 `wait='auto'` regen-timeout gotcha
        does not apply here. `bake_images` inlines the product photos (network); offline/default-off
        renders placeholder tiles. Returns {path|html, digest, slug}."""
        from services.sim.harness import arc_report as _ar

        payload = self.state_store.load(slug) or {}
        arc = _ar.assemble_arc(payload)
        if bake_images:
            _ar.bake_arc_images(arc, fetch_fn or _ar.default_fetch())
        html = _ar.render_arc_html(arc)
        digest = _ar.arc_digest(arc)
        out: dict[str, Any] = {"slug": slug, "digest": digest, "sessions": len(arc.get("sessions") or [])}
        if write:
            out["path"] = _ar.write_arc_report(html, slug, out_dir=out_dir)
        else:
            out["html"] = html
        return out

    def arc_gallery(self, slug: str, drop: int = 1) -> dict[str, Any]:
        """Return the FULL feed for drop `drop` (1-indexed over the regen drops; drop 0 = the seed
        feed) so the MCP layer can render it as a downscaled image board (CD #305). Read-only over
        delta_history — no feed rebuild."""
        from services.sim.harness import arc_report as _ar

        payload = self.state_store.load(slug) or {}
        return _ar.gallery_for_drop(payload, drop)

    def snapshot(self, slug: str) -> dict[str, Any]:
        """A legible read of a user's persisted state (the reshape ledger + saved shelf + feed
        summary + the recent interaction history) — for inspection, not a full feed dump."""
        mart, payload = self._load_mart(slug)
        feed = mart.feed or {}
        return {
            "slug": slug,
            "meta": payload.get("meta") or {},
            "state": mart.state_view(),
            "saved": list(mart.saved_collection),
            "dirty": mart.dirty,
            "turn": mart.turn,
            "feed_size": feed.get("size"),
            "feed_ratio": feed.get("ratio"),
            "shown_total": mart.shown_total(),
            "history_tail": list(mart.history)[-8:],
        }


def _capture_view(r: Any) -> dict[str, Any]:
    """Trim a CaptureRecord to the JSON the sandbox surfaces (mirrors episode._capture_record_view)."""
    return {
        "sha": r.sha,
        "expected_garments": r.expected_garments,
        "route": r.route,
        "extracted": r.extracted,
        "inserted": r.inserted,
        "merged": r.merged,
        "photo_failed": r.photo_failed,
        "error": r.error,
        "items": [
            {"category": it.category, "subcategory": it.subcategory, "color": it.color, "name": it.name}
            for it in r.items
        ],
    }
