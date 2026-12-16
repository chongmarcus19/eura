#!/usr/bin/env python3
"""Eura Persistent Sandbox MCP — local stdio server (CD #294).

The persistent all-in-one Eura loop as MCP tools: show clothes -> coach -> feed -> react ->
leave -> come back, evolved. A thin wrapper over `services.sim.harness.sandbox.Sandbox` (the
graded `Episode`'s persistent cousin), which drives the SAME shared verbs the harness uses.

Tools:
  sandbox_create    seed (or re-seed) a durable test_sim_* user (persona preset or raw + kwargs)
  sandbox_show      capture a folder of garment photos into the user's closet (real ingest)
  sandbox_coach     one coaching turn (real EuraController via eura_mcp; async-kickoff)
  sandbox_feed      rebuild the profile from the DB + fire a drop -> feed + delta
  sandbox_react     gesture / typed feedback -> writes the toward/away ledger (no regen)
  sandbox_delta     the last drop's feed diff
  sandbox_arc_report  assemble the full evolution arc -> self-contained HTML + digest (async; auto_open)
  sandbox_arc_gallery one drop's full feed as a downscaled image board
  sandbox_open_report open an arc report (latest or a given path) in the local default browser
  sandbox_snapshot  a legible read of the persisted state
  sandbox_reset     tear the user down (DB + local store, in lockstep)
  sandbox_list      every persisted sandbox user

Persistence: closet + taste in the REAL DB; the Mart ledger + feed in LOCAL JSON behind
StateStore (CD #294). Frozen replay is wired so repeated drops don't re-pay SerpAPI/LLM.

Run from backend/:
    cd backend && python -m sandbox_mcp.server
Requires the backend's own env (.env: DB_*, ANTHROPIC_API_KEY, OPENAI_API_KEY, SERPAPI_KEY).
The CV + feed legs are live; the test_sim_* guardrail keeps the DB clean (prod-is-dev, CD #289).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import threading
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

# We reuse eura_mcp's set_profile/send_message IN-PROCESS (via build_live_sandbox). Importing
# eura_mcp.server otherwise spawns its prewarm thread — a ~27s GIL-heavy torch import that would
# fire on our FIRST tool call and starve this single-process asyncio server's event loop (so even
# sandbox_list times out). Opt out: our coach path warms the coaching stack lazily off the loop.
os.environ.setdefault("EURA_MCP_NO_PREWARM", "1")

_BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND))

with contextlib.suppress(Exception):  # optional in headless/test contexts
    from dotenv import load_dotenv

    load_dotenv(_BACKEND / ".env")

from sandbox_mcp.jobs import JobRegistry  # noqa: E402 — after sys.path/env setup above

mcp = FastMCP("eura-sandbox")

# The live Sandbox is built lazily on first use (it pulls a DB connection; the ~100s CV load is
# deferred further, to the first `show` / the prewarm below). Tests inject a fake by setting
# `_sandbox_instance` directly, so the tool bodies stay exercisable offline.
_sandbox_instance: Any = None
_sandbox_lock = threading.Lock()

# Frozen replay mode for the lazily-built live sandbox (env override; default record).
_REPLAY = False


def _sandbox() -> Any:
    """The active Sandbox — the injected instance if set (tests), else a lazily-built live one.
    Thread-safe (the startup prewarm and a tool call can race), and lightweight: building the sandbox
    does NOT load CV — that's deferred to `show`/`prewarm`, so the first tool call returns quickly."""
    global _sandbox_instance
    if _sandbox_instance is not None:
        return _sandbox_instance
    with _sandbox_lock:
        if _sandbox_instance is None:
            with contextlib.redirect_stdout(sys.stderr):  # keep model/DB chatter off the JSON-RPC stream
                from services.sim.harness.live import build_live_sandbox

                _sandbox_instance = build_live_sandbox(replay=_REPLAY)
    return _sandbox_instance


# NB: we deliberately do NOT background-prewarm the CV models. Loading FASHN + FashionCLIP is a
# ~2-minute, GIL-heavy torch operation; doing it in a background thread STARVES this single-process
# server's asyncio event loop, so even a trivial tool (sandbox_list) can't respond and the client
# marks the server dead. Instead CV stays lazy (first `show` only) and `sandbox_show` runs it OFF
# the event loop via asyncio.to_thread, so the server stays responsive to every other tool.


# Async-kickoff registry (CD #301/#302): sandbox_feed(regen) + sandbox_view(baked) do work that can
# exceed the MCP 4-min ceiling, so they run in a background thread and return a job_id the caller
# polls via *_status. Fast paths (first-feed, unbaked-view) stay synchronous.
_jobs = JobRegistry()


def _flush() -> None:
    """Persist the frozen record stores after a drop so identical queries replay for free."""
    sb = _sandbox_instance
    frozen = getattr(sb, "_frozen", None)
    if frozen is not None:
        with contextlib.suppress(Exception):
            frozen.flush()


def _has_existing_feed(sb: Any, slug: str) -> bool:
    """True if this user has ANY persisted evolution state — a feed, a prior drop/turn, recorded
    drops, or interaction history. Under `wait='auto'` a regen with prior state takes the async path;
    only a PRISTINE first build (no state at all) stays sync.

    Broadened from a bare `ledger.feed` check (CD #307 gotcha): a regen fired after reactions-but-
    before the first persisted feed — or when the stored feed was momentarily absent — was under-
    detected as 'no existing feed', so it ran the heavy build SYNCHRONOUSLY and hit the 4-min MCP
    ceiling. Any prior state now routes a regen async (the safe path); the caller polls. Read from
    the local store only (no DB, no build), so the decision itself is near-instant."""
    try:
        ledger = (sb.state_store.load(slug) or {}).get("ledger") or {}
        return bool(ledger.get("feed") or ledger.get("turn") or ledger.get("drops_shown") or ledger.get("history"))
    except Exception:
        return False


def _err(e: Exception) -> dict[str, Any]:
    return {"error": f"{type(e).__name__}: {e}"}


# --------------------------------------------------------------------------- #
# Tools                                                                       #
# --------------------------------------------------------------------------- #
@mcp.tool()
def sandbox_create(
    user_id: str,
    persona_id: str | None = None,
    blank: bool = False,
    taste_identity: dict | None = None,
    known_facts: dict | None = None,
    owns: list[str] | None = None,
    occasion: str | None = None,
) -> dict:
    """Create (or restart) a durable sandbox user. `user_id` MUST start with 'test_sim_'.

    Two ways to seed:
      - persona_id: one of the roster (marcus/dev/theo/cole) — seeds that persona's taste + heard
        wardrobe (its slug is IGNORED in favor of `user_id`). `blank=True` seeds NOTHING (bare
        user row) for the cold-start / elicitation axis.
      - raw: pass taste_identity / known_facts / owns / occasion directly (all-None = blank base).

    Resets the DB user AND the local store first (in lockstep), so create is idempotent.
    """
    try:
        sb = _sandbox()
        if persona_id:
            from services.sim.harness.personas import build_sim_persona

            persona = build_sim_persona(persona_id, blank=blank)
            persona.slug = user_id  # drive the user_id the caller chose, not the roster default
            return sb.create(persona)
        return sb.create(user_id, taste_identity=taste_identity, known_facts=known_facts, owns=owns, occasion=occasion)
    except Exception as e:
        return _err(e)


@mcp.tool()
async def sandbox_show(user_id: str, folder: str, limit: int = 0) -> dict:
    """SHOW clothes: capture every image in `folder` into the user's closet through the REAL ingest
    pipeline (segment -> FashionCLIP -> closet_items source='seen'). Tags come from a sidecar
    manifest.json or the filename convention. `limit` caps images (0 = all). The next feed reflects
    the new wardrobe.

    NOTE: the FIRST show loads the CV models (~2 min); it's run OFF the event loop (asyncio.to_thread)
    so the server stays responsive, and later shows are fast (models stay warm)."""
    try:
        from services.sim.harness.sourcer import source_local_folder

        images = source_local_folder(folder, persona_id=user_id)
        if limit:
            images = images[:limit]
        if not images:
            return {"slug": user_id, "captured": 0, "warning": f"no images found in {folder}"}
        # capture is blocking + GIL-heavy (CV) — run it in a worker thread so the event loop (and
        # every other tool) stays responsive while it runs.
        return await asyncio.to_thread(_sandbox().show, user_id, images)
    except Exception as e:
        return _err(e)


@mcp.tool()
async def sandbox_coach(
    user_id: str, text: str, shop: str = "default", camera_result: str | dict | None = None, wait: str = "auto"
) -> dict:
    """One coaching turn through the real EuraController (eura_mcp send_message). Writes the transcript
    + session memory to the DB (durable taste/known_facts land at session distillation); the next feed
    rebuilds from the DB. `shop`/`camera_result` pass through to the build-loop gates.

    The FIRST turn pays a cold-start (controller + knowledge/memory + first LLM/embedding warmup) that
    can exceed the MCP 4-min ceiling, so by default (`wait='auto'`) coaching KICKS OFF in the background
    and returns `{status:'building', job_id}` — poll `sandbox_coach_status(user_id, job_id)` until it
    returns the coaching reply. (Unlike sandbox_feed, the slow turn is the FIRST one, so auto == async
    here.) `wait='sync'` forces the blocking turn (only for a warm controller you know is fast).

    Concurrency: dedup is per user (`coach:<user>`) so two coach turns for one user can't run at once
    and race the cached controller/session; poll the turn to complete before the next coach or feed."""
    try:
        sb = _sandbox()
        if wait == "sync":
            return await sb.coach(user_id, text, shop=shop, camera_result=camera_result)

        def _build() -> dict:
            import asyncio as _a  # the async turn runs in a worker thread with its own loop

            return _a.run(sb.coach(user_id, text, shop=shop, camera_result=camera_result))

        job_id = _jobs.kickoff(f"coach:{user_id}", _build)
        return {"slug": user_id, "status": "building", "job_id": job_id, "poll": "sandbox_coach_status"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_coach_status(user_id: str, job_id: str) -> dict:
    """Poll a `sandbox_coach` kickoff. Returns `{status:'building'}` (still working), the full coaching
    turn on `complete` (response / intent / knowledge_fired / latency_ms / state_diff / build_loop),
    `{status:'failed', error}`, or `{status:'unknown'}` if the id is stale (server restarted — re-fire
    sandbox_coach). Each poll is instant."""
    job = _jobs.get(job_id)
    if job.get("status") == "complete":
        return {"status": "complete", **(job.get("result") or {})}
    if job.get("status") == "failed":
        return {"status": "failed", "error": job.get("error")}
    return {"status": job.get("status"), "job_id": job_id}


@mcp.tool()
async def sandbox_feed(user_id: str, regen: bool = True, wait: str = "auto") -> dict:
    """Build (or return) the user's feed. Rebuilds the profile from the DB first, then fires a DROP
    (regen=True) returning the v0->v1 delta, or returns the persisted drop as-is (regen=False).

    A REGEN drop can exceed the MCP 4-min ceiling, so by default (`wait='auto'`) the FIRST feed
    returns synchronously (it's fast) while a REGEN kicks off in the background and returns
    `{status:'building', job_id}` — poll `sandbox_feed_status(user_id, job_id)` until complete.
    `wait='sync'` forces the blocking build; `wait='async'` forces the kickoff."""
    try:
        sb = _sandbox()
        go_async = wait == "async" or (wait == "auto" and regen and _has_existing_feed(sb, user_id))
        if not go_async:
            out = await sb.feed(user_id, regen=regen)
            _flush()
            return out

        def _build() -> dict:
            import asyncio as _a  # the async build runs in a worker thread with its own loop

            return _a.run(sb.feed(user_id, regen=regen))

        job_id = _jobs.kickoff(user_id, _build, on_success=lambda _r: _flush())
        return {"slug": user_id, "status": "building", "job_id": job_id, "poll": "sandbox_feed_status"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_feed_status(user_id: str, job_id: str) -> dict:
    """Poll a `sandbox_feed` kickoff. Returns `{status:'building'}` (still working), the full feed
    payload on `complete`, `{status:'failed', error}`, or `{status:'unknown'}` if the id is stale
    (server restarted — re-trigger `sandbox_feed`). Each poll is instant."""
    job = _jobs.get(job_id)
    if job.get("status") == "complete":
        return {"status": "complete", **(job.get("result") or {})}
    if job.get("status") == "failed":
        return {"status": "failed", "error": job.get("error")}
    return {"status": job.get("status"), "job_id": job_id}


@mcp.tool()
async def sandbox_react(
    user_id: str, signal: str | None = None, ref: str | dict | None = None, feedback: str | None = None
) -> dict:
    """React to the feed. Either a GESTURE (signal = positive/negative/interest on a card `ref`) or
    typed `feedback` ('less streetwear, more old-money'). Writes the toward/away ledger DIRECTLY
    (no mart_events); the drop is DEFERRED to the next feed.

    `ref` is EITHER an exact identity — `{"title": ..., "source": ...}`, which is what a real card
    tap carries — OR a look_id / item title / brand string. Prefer the identity: R3 Pass C (C4), a
    brand-shaped string that describes several cards equally now resolves to NOTHING rather than
    silently pinning whichever sat first in the feed, so a bare "Nautica" against two Nautica cards
    is an honest no-op. The string form is kept so existing scripted arcs still run."""
    try:
        out = await _sandbox().react(user_id, signal=signal, ref=ref, feedback=feedback)
        _flush()
        return out
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_delta(user_id: str) -> dict:
    """The last drop's feed diff (kept/new/dropped/moved + change_rate) — what changed the last time
    a drop fired. None until the user has had a drop-over-drop transition."""
    try:
        return _sandbox().delta(user_id)
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_view(user_id: str, bake_images: bool = True) -> dict:
    """Render the user's PERSISTED feed as a human-viewable HTML picture-board (each look + the
    standalone pieces + the reaction/activity panel + saved shelf), write it to evals/sandbox/, and
    return the path — open it in a browser to LOOK at what Eura is bringing this person. Does NOT
    build a feed (call sandbox_feed first).

    `bake_images=True` inlines product photos (fetches ~17 images) — that can exceed the MCP 4-min
    ceiling, so it kicks off in the background and returns `{status:'building', job_id}`; poll
    `sandbox_view_status(user_id, job_id)`. `bake_images=False` renders instantly (placeholder tiles)
    and returns the path synchronously."""
    try:
        sb = _sandbox()
        if not bake_images:
            return sb.view(user_id, bake_images=False, write=True)
        job_id = _jobs.kickoff(user_id, lambda: sb.view(user_id, bake_images=True, write=True))
        return {"slug": user_id, "status": "building", "job_id": job_id, "poll": "sandbox_view_status"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_view_status(user_id: str, job_id: str) -> dict:
    """Poll a `sandbox_view` (baked) kickoff. Returns `{status:'building'}`, `{status:'complete',
    path, ...}` (the written HTML board), `{status:'failed', error}`, or `{status:'unknown'}` if the
    id is stale. Open the returned `path` in a browser."""
    job = _jobs.get(job_id)
    if job.get("status") == "complete":
        return {"status": "complete", **(job.get("result") or {})}
    if job.get("status") == "failed":
        return {"status": "failed", "error": job.get("error")}
    return {"status": job.get("status"), "job_id": job_id}


def _open_local(path: str) -> bool:
    """Open a file in the founder's DEFAULT BROWSER. This MCP runs locally on the founder's machine,
    so this pops the report window on THEIR desktop straight from a CD tool call — no Chrome
    extension / browser-automation MCP needed. A `file://` URI makes the browser (not a text editor)
    render the HTML; falls back to the OS default handler on Windows. Best-effort: a headless/remote
    host where no browser can launch returns False rather than raising (the `path` is still returned)."""
    try:
        p = Path(path)
        if not p.exists():
            return False
        import webbrowser

        if webbrowser.open(p.resolve().as_uri()):
            return True
        if os.name == "nt":  # webbrowser can no-op on some Windows setups — use the shell association
            os.startfile(str(p))
            return True
        return False
    except Exception:
        return False


def _latest_arc_report(user_id: str = "") -> str:
    """The newest arc report on disk (arc filenames are timestamp-suffixed, so name sort == time
    sort). Scoped to `user_id` when given, else the newest across all users. '' if none exist yet."""
    from services.sim.harness.arc_report import DEFAULT_REPORT_DIR

    d = Path(DEFAULT_REPORT_DIR)
    if not d.exists():
        return ""
    pattern = f"arc_{user_id}_*.html" if user_id else "arc_*.html"
    files = sorted(d.glob(pattern), key=lambda p: p.name)
    return str(files[-1]) if files else ""


@mcp.tool()
def sandbox_arc_report(user_id: str, auto_open: bool = False) -> dict:
    """Assemble the user's FULL evolution arc into a self-contained HTML report + a compact text
    digest — makes an arc REVIEWABLE after the chat closes (CD #305/#307). Five sections: seed /
    per-SESSION blocks (interactions + the drop, with static-look visibility) / convergence / flags /
    signal-latency. PURE READ over the persisted store (delta_history / coaching_history / the
    ledger) — it NEVER re-runs a feed, so it's fast + deterministic.

    Bakes product images into the HTML (fetches over the network), which can approach the MCP ceiling,
    so it KICKS OFF in the background and returns `{status:'building', job_id}`; poll
    `sandbox_arc_report_status(user_id, job_id)`. On complete you get `{path, digest, sessions}` —
    open `path` in a browser for the rich visual; the `digest` is the cheap inline read.

    `auto_open=True`: when the build finishes, POP the report in the founder's default browser
    automatically (this MCP runs locally, so no browser extension is needed) — the one-shot
    react -> regen -> report -> see-it flow. The status still returns the `path` either way."""
    try:
        sb = _sandbox()
        on_success = None
        if auto_open:

            def on_success(result: Any) -> None:
                if isinstance(result, dict) and result.get("path"):
                    _open_local(result["path"])

        job_id = _jobs.kickoff(
            f"arc:{user_id}", lambda: sb.arc_report(user_id, bake_images=True, write=True), on_success=on_success
        )
        return {"slug": user_id, "status": "building", "job_id": job_id, "poll": "sandbox_arc_report_status"}
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_open_report(user_id: str = "", path: str = "") -> dict:
    """Open an arc report in the founder's default browser (this MCP runs locally on their machine).
    Pass an explicit `path`, or a `user_id` to open that user's NEWEST report in evals/sandbox/ (or
    omit both for the newest report overall). Use this to re-open a past report, or after a plain
    `sandbox_arc_report` when you didn't pass `auto_open`. Returns `{opened, path}`."""
    try:
        target = path or _latest_arc_report(user_id)
        if not target:
            return {"opened": False, "note": "no report found — run sandbox_arc_report first"}
        return {"opened": _open_local(target), "path": target}
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_arc_report_status(user_id: str, job_id: str) -> dict:
    """Poll a `sandbox_arc_report` kickoff. Returns `{status:'building'}`, `{status:'complete', path,
    digest, sessions}`, `{status:'failed', error}`, or `{status:'unknown'}` if the id is stale
    (server restarted — re-trigger). Open the returned `path` in a browser; read the `digest` inline."""
    job = _jobs.get(job_id)
    if job.get("status") == "complete":
        return {"status": "complete", **(job.get("result") or {})}
    if job.get("status") == "failed":
        return {"status": "failed", "error": job.get("error")}
    return {"status": job.get("status"), "job_id": job_id}


@mcp.tool()
def sandbox_arc_gallery(user_id: str, drop: int = 1) -> list:
    """The FULL feed for drop `drop` as a DOWNSCALED image board (CD #305) — see the actual clothing
    Eura brought on that drop. `drop` is 1-indexed over the regen drops; `drop=0` is the seed feed.
    Read-only over the persisted delta_history (no feed rebuild). Returns a mixed text+image board."""
    try:
        gallery = _sandbox().arc_gallery(user_id, drop)
        return _arc_board(gallery)
    except Exception as e:
        return [f"error: {type(e).__name__}: {e}"]


def _arc_board(gallery: dict) -> list:
    """Render a gallery spec (one drop's feed) as a visual board: a header, then each look container
    and standalone piece with a DOWNSCALED inlined image (reuses preview.py fetch + downscale)."""

    from services.mart.harness.preview import downscale_image, fetch_image_bytes

    if not gallery.get("found"):
        return [gallery.get("note") or "drop not found"]

    def _thumb(url: str):
        got = fetch_image_bytes(url or "")
        if not got:
            return None
        small = downscale_image(got[0], max_px=240, quality=55) or got
        return Image(data=small[0], format=small[1])

    feed = gallery.get("feed") or {}
    delta = gallery.get("delta") or {}
    board: list = [
        f"{gallery.get('label')} — ratio {feed.get('ratio')} · size {feed.get('size')}"
        + (f" · change_rate {delta.get('change_rate')}" if delta.get("change_rate") is not None else "")
    ]
    for le in feed.get("looks", []) or []:
        board.append(
            f"\n=== LOOK: {le.get('name')} [{le.get('taste_lane')}] — {le.get('covered')}/{le.get('role_total')} roles ==="
        )
        for it in le.get("items", []) or []:
            board.append(
                f"  · {it.get('slot')}: {(it.get('title') or '')[:56]} | {it.get('brand') or '?'} | {it.get('price') or '?'}"
            )
            img = _thumb(it.get("image_url") or "")
            if img:
                board.append(img)
    if feed.get("items"):
        board.append("\n=== STANDALONE PIECES ===")
    for it in feed.get("items", []) or []:
        reg = it.get("brand_graph_match") or "?"
        board.append(
            f"[{it.get('origin') or '?'}] {(it.get('title') or '')[:56]} | {it.get('brand') or '?'} ({reg}) | {it.get('price') or '?'}"
        )
        img = _thumb(it.get("image_url") or "")
        if img:
            board.append(img)
    return board


@mcp.tool()
def sandbox_snapshot(user_id: str) -> dict:
    """A legible read of the user's persisted state: the reshape ledger, saved shelf, feed summary,
    dirty status, and the recent interaction history."""
    try:
        return _sandbox().snapshot(user_id)
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_reset(user_id: str) -> dict:
    """Tear the user down COMPLETELY — DB cascade + local store, in lockstep (CD #294 fix b)."""
    try:
        return _sandbox().reset(user_id)
    except Exception as e:
        return _err(e)


@mcp.tool()
def sandbox_list() -> dict:
    """Every persisted sandbox user (the roster + the sweep list for teardown)."""
    try:
        return {"users": _sandbox().list_users()}
    except Exception as e:
        return _err(e)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
