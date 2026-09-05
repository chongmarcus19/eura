#!/usr/bin/env python3
"""Eura Profile Injection MCP — local stdio server.

Four tools (V0): set_profile, send_message, inspect_state, reset. Routes through
the real MiraController; seeds synthetic `test_`-prefixed users. See
EURA_MCP_IMPLEMENTATION_PLAN.md.

Run from backend/ (so backend modules import cleanly):
    cd backend && python -m eura_mcp.server
Requires the backend's own env (.env: DB_*, ANTHROPIC_API_KEY, OPENAI_API_KEY).
`send_message` exercises the full coaching stack; the other three need only DB.
"""

from __future__ import annotations

import asyncio
import base64 as _b64_mod
import contextlib
import os
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

# Make backend importable AND load its .env by ABSOLUTE path, so the server works
# regardless of the launcher's cwd. (Claude Desktop does not reliably honor the
# configured `cwd`; PYTHONPATH in the client config covers `-m` module resolution,
# and the absolute-path .env load below covers DB / API creds.)
_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))
load_dotenv(_BACKEND / ".env")

# Lightweight imports only at startup, so the server answers initialize/tools-list
# instantly. The heavy MiraController/CV stack (torch, FashionCLIP) is imported
# lazily on the first send_message — see _send_pool(). DB chatter is kept off the
# stdout JSON-RPC stream.
with contextlib.redirect_stdout(sys.stderr):
    from eura_mcp import build_loop, diagnostics
    from eura_mcp.profiles import (
        ProfileError,
        format_weather,
        inspect_profile_async,
        read_scenario,
        reset_profile,
        seed_closet_from_photos,
        seed_profile,
        seed_scenario,
        slug_to_uuid,
    )
    from services.storage.closet_db import ClosetDatabase

    _db = ClosetDatabase()

mcp = FastMCP("eura-profile-injection")

# The controller pool is created lazily: constructing a MiraController pulls in
# torch / FashionCLIP (~10-30s), which must not block server startup. DB-only
# tools (set_profile / inspect_state / reset) run without it.
_real_pool = None


class _StubPool:
    """No-op pool for DB-only ops before any controller has been created."""

    def invalidate(self, user_id):
        return 0

    def peek(self, user_id):
        return None

    def active_modalities(self, user_id):
        return []


def _db_pool():
    """Pool view for DB-only ops: the real pool if a turn created it, else a stub
    (nothing is cached yet, so there's nothing to invalidate/peek)."""
    return _real_pool if _real_pool is not None else _StubPool()


def _send_pool():
    """Real controller pool, imported + created on first use (pulls torch/CV)."""
    global _real_pool
    if _real_pool is None:
        with contextlib.redirect_stdout(sys.stderr):
            from eura_mcp.controller_pool import ControllerPool

            _real_pool = ControllerPool()
    return _real_pool


def _prewarm() -> None:
    """Load the MiraController/CV stack (torch, FashionCLIP) in the background at
    startup, so the first send_message doesn't pay the cold ~10-30s model load —
    which can exceed the MCP client's tool-call timeout. Best-effort; the lazy
    path in _send_pool still works if this fails.

    Imports the module directly (no stdout redirect) on purpose: redirect_stdout
    swaps the PROCESS-WIDE sys.stdout, so doing it from a background thread could
    clobber a concurrent JSON-RPC write on the main thread. Model-load output goes
    to stderr via logging, so the protocol stream stays clean without a redirect.
    """
    try:
        import importlib

        importlib.import_module("eura_mcp.controller_pool")
    except Exception:
        pass


# Prewarm loads the torch/CV stack (~27s import) so this server's own first send_message is fast.
# It's harmless HERE (runs at idle startup before Desktop calls a tool), but another process that
# IMPORTS this module (the sandbox MCP reuses set_profile/send_message in-process) would have this
# 27s GIL-heavy load fire on ITS first tool call and starve ITS event loop. So the importer can
# opt out via EURA_MCP_NO_PREWARM=1 and warm the stack on its own terms.
if os.getenv("EURA_MCP_NO_PREWARM") != "1":
    threading.Thread(target=_prewarm, name="eura-mcp-prewarm", daemon=True).start()


@mcp.tool()
def set_profile(
    user_id: str,
    taste_identity: dict | None = None,
    known_facts: dict | None = None,
    sessions_summary: list[dict] | None = None,
    lifecycle_state: str | None = None,
    owns: list[str] | None = None,
    in_play: str | None = None,
    occasion: str | None = None,
    colors: dict | None = None,
) -> dict:
    """Seed a synthetic test user, then return the seeded state for confirmation.

    user_id: readable slug, MUST start with 'test_' (e.g. 'test_preppy_01').
    taste_identity: dict written to users.taste_identity (clean overwrite).
    known_facts: NESTED spec shape — {identity:{}, preferences:[], life_context:[], rejections:[]}.
                 Routed per the verified destination table (rejections -> dislikes_constraints, etc.).
    sessions_summary: optional list of prior-session summaries (distilled_sessions rows).
    lifecycle_state: optional INERT placeholder (no DB column yet; not read by coaching).
    colors: seed the TWO DISTINCT color axes coaching renders separately (it never collapses one
            into the other): {"analysis": {"season": "cool summer", "undertone": "cool",
            "best_colors": ["navy","charcoal"]}, "gravitates_toward": ["rust","olive"]}.
            `analysis` -> users.color_palette ("Colors that flatter him (color analysis)");
            `gravitates_toward` -> user_style_dna.color_preferences.gravitates_toward
            ("Colors he gravitates toward (stated preference)"). They can diverge on purpose.

    Build-loop fixture fields (all optional, TEST-only):
    owns: declared wardrobe, plain language (["black tee","burgundy pants"]) — rendered as
          KNOWN/mentioned items so the propose->gap->substitute path is reproducible.
    in_play: the item being built around this session ("burgundy pants") — stored for reference.
    occasion: where they're going ("dinner") — applied to the live FSM on each send_message.
    """
    try:
        return seed_profile(
            _db,
            _db_pool(),
            user_id,
            taste_identity,
            known_facts,
            sessions_summary,
            lifecycle_state,
            owns=owns,
            in_play=in_play,
            occasion=occasion,
            colors=colors,
        )
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
def set_closet_from_photos(user_id: str, folder: str, max_items: int = 5) -> dict:
    """Build a REAL seen-track closet for a test persona from a folder of garment photos.

    user_id: readable slug, MUST start with 'test_'.
    folder:  a directory of images (.jpg/.jpeg/.png/.webp); each is run through the exact
             production camera-ingest pipeline -> real FASHN segmentation + FashionCLIP IMAGE
             embeddings + dedup, i.e. genuine `source='seen'` closet_items rows identical to a
             live camera invoke. The seen-track counterpart to set_profile's heard `owns`.
    max_items: cap on garments extracted per photo (default 5).

    Runs standalone (creates the user if absent) or after set_profile to enrich a persona. Needs
    CV weights + an OpenAI key on the host; per-photo failures are reported, not raised."""
    try:
        return seed_closet_from_photos(_db, _db_pool(), user_id, folder, max_items=max_items)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
def set_scenario(
    user_id: str,
    in_play: str | None = None,
    occasion: str | None = None,
    weather: dict | None = None,
) -> dict:
    """Set/replace just the per-session SCENARIO (in_play + occasion + weather) on an
    already-seeded user — no profile re-seed, no DB write. `occasion` is applied to the live
    FSM on the next send_message; `in_play` is stored for reference (the transcript names it
    in-turn). `weather` is a TEST-only MOCK — pass {"temp_f": 80, "condition": "clear"} (or a
    plain string) and it is rendered into the coaching prompt's SESSION CONTEXT "Weather:" line
    via state.context on the next send_message; there is no product weather feed. Use to run
    several scenarios against one seeded wardrobe without re-seeding."""
    try:
        return seed_scenario(_db, _db_pool(), user_id, in_play=in_play, occasion=occasion, weather=weather)
    except ProfileError as e:
        return {"error": str(e)}


def _stash_shop_results(out: dict, products: list, data: dict) -> str:
    """Persist a shop turn to evals/shop/<...>.json with images BAKED IN (downscaled
    base64) AT CAPTURE TIME. Google thumbnail URLs are transient, so baking now is what
    lets an old shop result still render weeks later — the point of a longitudinal log
    (same idea as feed_calibration.jsonl). The eura-mart-harness MCP's
    view_shop_results / get_shop_results / open_shop_results render from these stashes.
    Returns the stash filename. Never raises — a stash failure must not break the turn."""
    import base64 as _b64
    import datetime as _dt
    import json as _json

    from eura_mcp import build_loop
    from services.mart.harness.preview import downscale_image, fetch_image_bytes

    try:
        query = (data or {}).get("query")
        budget = (data or {}).get("budget_max")
        baked = []
        for p in products:
            rec = dict(p)  # copy — never mutate the live products the board still renders
            fetched = fetch_image_bytes(p.get("image_url") or "")
            if fetched:
                small = downscale_image(fetched[0], max_px=400, quality=72) or fetched
                rec["image_b64"] = "data:image/{};base64,{}".format(small[1], _b64.b64encode(small[0]).decode("ascii"))
            baked.append(rec)
        stash = {
            "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "user_id": out.get("user_id"),
            "query": query,
            "budget_max": budget,
            "shop_grade": build_loop.grade_shop(products, budget),
            "response": out.get("response"),
            "products": baked,
        }
        d = _BACKEND.parent / "evals" / "shop"
        d.mkdir(parents=True, exist_ok=True)
        user = str(out.get("user_id") or "user").replace("/", "_")
        name = f"shop_{user}_{_dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        (d / name).write_text(_json.dumps(stash, ensure_ascii=False), encoding="utf-8")
        return name
    except Exception as e:  # stash is a convenience log; never fail the turn over it
        return f"(stash failed: {type(e).__name__})"


# Build-loop shop gate: a per-test-user STICKY override for EURA_SHOP_ENABLED. An explicit
# shop="on"/"off" on send_message sets it; it persists across the user's turns and is cleared
# by reset() (the run boundary) → the next run falls back to the env default (off). Keyed by
# user_uuid. Test-harness state only; the live controller path is untouched.
_shop_override: dict[str, bool] = {}

# The same gate for the VISUAL CARD surface. EURA_VISUAL_CARDS_ENABLED is DEFAULT OFF and unset on
# every dev machine, which meant every card path in the harness reported outcome=flag_off and no
# wave had ever exercised one. CD's wave-3 question -- did the shopping products arrive as cards or
# only as narrated text -- was unanswerable for that reason: the channel had never been switched on
# to be tested. Separate from the shop gate on purpose, exactly as the two flags are separate in
# config: a card is a comprehension aid and a product is commerce, and they ship and roll back
# independently.
_cards_override: dict[str, bool] = {}

# Is a phone listening on the sidecar? In prod this is `sessions.live_for_user(user_id) is not
# None`, and when it's None her invoke goes nowhere and the screen stays black — bug #385. The sim
# had no way to express "no phone", so that bug was structurally unreachable here and only a device
# could find it. Default True (a handset is normally attached); set_camera(phone_connected=False)
# reproduces #385 with no hardware.
_phone_attached: dict[str, bool] = {}

# cv_context TIMING model (sim→prod convergence). Prod's invocation-frame ingest runs the CV read as
# a FIRE-AND-FORGET background task (controller/closet_ingest._run_invocation_cv, "tens of seconds")
# that calls set_cv_context a turn LATER — so on the turn she's SHOWN the outfit, prod coaching reads
# get_fresh_cv_context() == None (BLIND), and only a SUBSEQUENT turn sees the read (fresh within
# CV_CONTEXT_MAX_AGE_SECONDS, then aged out). The sim used to write set_cv_context SYNCHRONOUSLY in
# send_message, making coaching AWARE that same turn — the exact fork. We model prod's one-turn
# latency: STASH the read here on the camera turn, PROMOTE it to state at the top of the NEXT
# send_message. Keyed by user_uuid — the pooled controller/state persists across turns for a user
# (eura_mcp/controller_pool.get), so the promotion reaches the same state the next turn reads.
# Cleared by reset() at the run boundary. Sim-only — this timing model never lives on prod state.
_PENDING_CV_CONTEXT: dict[str, dict] = {}


def _owned_closet_names(user_uuid: str) -> list[str]:
    """The user's closet item NAMES, for the camera sim's cv_context name-overlap (Phase 3). Reads
    the SAME set prod reconciles a fresh sighting against — ACTIVE + ARCHIVED (still owned), never
    OFFBOARDING/REMOVED (see closet_ingest._build_ingest_deps.existing_fetch). Never raises: a closet
    read failing must cost the match signal, not the whole turn."""
    try:
        rows = _db.get_user_items(user_uuid, lifecycle_states=["ACTIVE", "ARCHIVED"])
        return [r["name"] for r in rows if r.get("name")]
    except Exception:
        return []


@contextlib.contextmanager
def _shop_config_override(enabled: bool | None):
    """Patch utils.config.EURA_SHOP_ENABLED for one turn (None = no override → leave the
    env/config default). Restored after. The handler reads the flag at call time, so this
    monkeypatch reaches it — mirrors how disable_knowledge patches the knowledge layer."""
    if enabled is None:
        yield
        return
    import utils.config as _cfg

    prev = _cfg.EURA_SHOP_ENABLED
    _cfg.EURA_SHOP_ENABLED = enabled
    try:
        yield
    finally:
        _cfg.EURA_SHOP_ENABLED = prev


@contextlib.contextmanager
def _cards_config_override(enabled: bool | None):
    """Patch utils.config.EURA_VISUAL_CARDS_ENABLED for one turn (None = leave the default).

    Same shape and same reason as the shop override above: the card gate reads the flag at CALL
    TIME (`reference_card` re-reads it per resolve), so patching the module attribute reaches it.
    """
    if enabled is None:
        yield
        return
    import utils.config as _cfg

    prev = _cfg.EURA_VISUAL_CARDS_ENABLED
    _cfg.EURA_VISUAL_CARDS_ENABLED = enabled
    try:
        yield
    finally:
        _cfg.EURA_VISUAL_CARDS_ENABLED = prev


@mcp.tool()
async def send_message(
    user_id: str,
    text: str,
    modality: str = "voice",
    disable_knowledge: str = "off",
    shop: str = "default",
    cards: str = "default",
    shop_async: str = "immediate",
    camera_result: str | list | dict | None = None,
    verdict_photo: str | None = None,
    fail_vision: bool = False,
    fail_fork: bool = False,
    fail_timeout: bool = False,
    photo_folder: str | None = None,
    camera_mode: bool = False,
) -> dict:
    """Send a turn through the real MiraController and return response + diagnostics.

    SHOP TURNS: when the turn routes to shop_for_item (live product search), the return
    stays a lightweight TEXT dict — `products` (title/brand/price/source/image_url/
    product_url), `shop_grade`, and `shop_stash` (the saved filename). Images are NOT
    inlined per turn (that would burn vision tokens every turn). They're baked into the
    stash at capture; render them ON DEMAND from the eura-mart-harness MCP:
    view_shop_results() (inline pics), get_shop_results() (artifact card grid), or
    open_shop_results() (full-size browser) — newest by default. Every other turn
    returns the usual diagnostics dict unchanged.

    camera_result (build-loop camera SIMULATION): a SCRIPTED on-body read, fed into the
    real analyze/rate path with no camera and no CV. Pass free text ("black tee tucked
    into burgundy pants, top runs long and a little baggy") for a neutral read, or a dict
    {score, reasoning, strengths, improvements} to script a good/bad verdict. Mechanism:
    stubs a fresh frame so the rating frame-gate passes, then a test-only monkeypatch of
    the scorer returns this read instead of running vision; restored after the turn. Pair
    with a "how's this look?"-style `text` so the turn routes to analyze_outfit. Use it to
    run Eura's invite -> see -> verdict loop. Independent of the `camera_invite` signal.
    The SAME read ALSO becomes coaching's `cv_context`, but DEFERRED one turn to mirror prod's
    fire-and-forget CV read: it lands on the NEXT coaching turn, not the turn she's shown. So a
    COACHING turn (e.g. "what should I wear with this?") is aware of what's on the body starting
    the turn AFTER the show — BLIND on the show turn itself, exactly as prod (whose CV read runs
    as a background task and only reaches state a turn later). The items are echoed at
    `build_loop.cv_context_seen` on the turn they become live.

    Return (reconstructed read-only; no controller edits). Includes, IN ADDITION to
    response / latency_ms / intent / knowledge_count / knowledge_fired / state_diff:
      - `build_loop`: {proposed_items, named_specific, asked_gap,
        camera_invite{invited,soft}, capability_leak, in_play, occasion_applied, camera_sim}
        — the per-turn build-loop grading block.
      - `brevity_directive` and `prompt_has_prior_session/episodic_recall/insession_history/
        memory_fewshot` — prompt-assembly diagnostics ("why").
    (These are present in the dict even though the brief list above is shorter.)

    verdict_photo: run the REAL reasoner (OBSERVATION -> READ -> ROOM -> TASTE -> CALL) on an
    actual photo for THIS turn and hand the verdict to coaching. Unlike camera_result — which is
    scripted text and a stub frame, and therefore tests no vision at all — this is pixels.
    Accepts a local path (absolute, or relative to backend/) OR a FILENAME in a Drive folder,
    resolved local-first so existing callers are unaffected. `photo_folder` names the Drive
    folder for the filename form, e.g. "Eura Visual QA (pipeline)"; omit it for the default set.
    A Drive name is what makes a run reproducible on another machine — local paths silently make
    a run machine-specific.

    On a turn that computes one, the return carries the FULL verdict artifact under `verdict` —
    her actual read, not just the `verdict_active`/`verdict_disposition` flags. The key is ABSENT
    on turns that computed none, so "no verdict this turn" stays distinguishable from "the verdict
    was empty".

    Such a turn ALSO carries `reasoner_ms` (the whole look: resolve the photo, run the reasoner,
    land the frame), plus `a_ms` (perception) and `b_ms` (the taste-blind verdict) read straight
    off the phase runs. These are IN ADDITION to `latency_ms`, which times the coaching turn and
    nothing else — the reasoner runs before that timer starts, so on a photo turn the two numbers
    describe different halves and neither one is the turn's total. Same absent-key contract as
    `verdict`: no keys means she did not look, which a 0 would not say.

    disable_knowledge (B1 on/off diff): "off" (default), "selector" (zero the
    knowledge selector + celebrity-framework floor), or "selector+brand" (also
    zero brand-graph detection). Unknown values coerce to "off". Patches the
    knowledge layer per-turn at the MCP layer — the live controller path is
    untouched.

    shop (build-loop gate for shop_for_item): "default" | "on" | "off". STICKY per
    test-user — an explicit "on"/"off" sets the gate for THIS user and persists across
    every turn; "default" inherits the sticky value (or the EURA_SHOP_ENABLED env default
    = OFF). reset(user_id) clears it, so the next run starts from the default again. Patches
    utils.config.EURA_SHOP_ENABLED for the turn at the MCP layer; the live controller path
    is untouched. `shop_enabled` in the return shows the effective state. With it OFF, a
    shop_for_item turn deflects with NO live search (and no product narration).

    NOTE for an on/off A/B: vary the transcript per arm. The controller caches
    responses by transcript, so reusing one string short-circuits the pipeline on
    the repeat call (select_knowledge never runs) and that turn reports
    knowledge_fired=None / knowledge_count=None — a cache artifact, not a knowledge
    signal.
    """
    try:
        slug = user_id
        from eura_mcp.profiles import require_test_slug

        require_test_slug(slug)
    except ProfileError as e:
        return {"error": str(e)}

    user_uuid = slug_to_uuid(user_id)
    from services.memory.session_memory import load_tier1_memory

    # B1 knowledge on/off toggle — coerce unknown values to "off".
    mode = disable_knowledge if disable_knowledge in ("off", "selector", "selector+brand") else "off"

    # Build-loop shop gate (STICKY per user; reset() clears it). An explicit on/off sets it
    # for the run; "default"/unknown inherits the current sticky value (None → env default).
    if shop in ("on", "off"):
        _shop_override[user_uuid] = shop == "on"
    shop_enabled = _shop_override.get(user_uuid)  # None → fall back to the env/config default
    import utils.config as _shop_cfg

    shop_effective = shop_enabled if shop_enabled is not None else _shop_cfg.EURA_SHOP_ENABLED

    # Build-loop CARD gate, same stickiness and same run-boundary reset as the shop gate.
    if cards in ("on", "off"):
        _cards_override[user_uuid] = cards == "on"
    cards_enabled = _cards_override.get(user_uuid)
    cards_effective = cards_enabled if cards_enabled is not None else _shop_cfg.EURA_VISUAL_CARDS_ENABLED

    # The coaching turn can print to stdout; keep it off the MCP protocol stream.
    with contextlib.redirect_stdout(sys.stderr):
        controller = _send_pool().get(user_uuid, modality)

        # S7 -- INJECTED HANDLER TIMEOUT, armed for THIS TURN ONLY.
        #
        # Three of 28 runs in the shipping wave lost their opening turn to a real timeout, two
        # of them a funeral request, and the canned fallback discards what the user said and
        # asks them to start over. A fix for that cannot be measured without a timeout on
        # demand: there is no env override on `_HANDLER_TIMEOUTS`, and waiting for a natural
        # one is neither reliable nor affordable.
        #
        # `_execute_handler` reads this, shortens ITS OWN clock to 0.05s and clears the flag,
        # so the real handler is dispatched, the real `asyncio.wait_for` raises the real
        # `TimeoutError`, and the real fallback path runs. Only the clock is fake -- the
        # `fail_vision` rule, where the injected failure is raised at the same call the genuine
        # one raises from.
        #
        # ONE TURN, not the session: the point of S7 is that turn 2 is normal and the user
        # never restates anything, so a flag that stayed armed would test the opposite.
        if fail_timeout:
            controller._inject_timeout = True

        # INJECTED FORK FAILURE (Phase F, W1.6). The sibling of `fail_vision`, and it exists for
        # the one repair template no run in this workstream has ever selected:
        #
        #   FORK_READ_FAILED_LINE = "I got it, but my read didn't come together. Give me one
        #                            more? [LOOK]"
        #
        # That line is BOARD-APPROVED COPY (#70, relayed #85) and it is one of the two templates
        # the pre-fix `_THE_ASK_RE` could not see. Condition 2 closed at four of five templates
        # because nothing could produce the fifth.
        #
        # PATCHED ON THE CONTROLLER, NOT IN PROD. `fail_vision` raises inside the try below
        # because that IS the prod call site; the fork failure is a FALSY RETURN from
        # `_await_text_verdict` rather than a raise, so the equivalent is to make that method
        # return False for this turn. Bound to the instance, so prod code carries no test hook
        # and `rating_handlers:1759` runs its real branch -- which is the whole point: the
        # repair, the guard and `protect_the_ask` are all the live path.
        if fail_fork:

            async def _no_fork_verdict(*_a, **_kw):
                return False

            controller._await_text_verdict = _no_fork_verdict  # type: ignore[method-assign]

        # Build-loop fixture: apply the seeded occasion to the live FSM, which
        # mira_controller reads (self.fsm.occasion) when assembling the coaching
        # context. The FSM only overwrites occasion on a freshly-parsed one, so a
        # seeded value persists through the turn. No controller/prompt edit.
        scenario = read_scenario(user_uuid)
        fsm = getattr(controller, "fsm", None)
        if scenario.get("occasion") and fsm is not None:
            controller.fsm.occasion = scenario["occasion"]

        # Build-loop weather MOCK (TEST-only): format the seeded weather into the readable
        # string the coaching prompt already renders (SESSION CONTEXT "Weather:" line, fed from
        # state.context["weather"]). No CV, no feed, no prompt edit. Reset rebuilds the
        # controller, so weather falls back to the state default ("mild") between personas.
        if scenario.get("weather") is not None:
            controller.state.context["weather"] = format_weather(scenario["weather"])

        # cv_context TIMING (see _PENDING_CV_CONTEXT): promote any read STASHED on the PREVIOUS
        # camera turn into state NOW — before the camera block below stashes THIS turn's read, and
        # before the get_fresh_cv_context() read further down. This is prod's fire-and-forget CV read
        # landing between turns: first available on the turn AFTER she was shown, then aging via the
        # freshness window. Doing it here keeps this turn BLIND to a read taken this turn, like prod.
        if user_uuid in _PENDING_CV_CONTEXT:
            controller.state.set_cv_context(_PENDING_CV_CONTEXT.pop(user_uuid))

        # Build-loop camera SIMULATION (test-only): feed a SCRIPTED on-body read into the
        # real analyze/rate path for THIS turn — no camera, no CV. Stub a fresh frame so the
        # rating frame-gate passes and it takes the camera-OFF sequential route to the
        # (monkeypatched) scorer, which returns the scripted read. Restored after the turn.
        _cam_sim = False
        _verdict_artifact: dict | None = None
        # HOW LONG SHE TOOK TO LOOK, as opposed to how long she took to talk (board
        # CAMERA-AND-IMAGE-TESTING B1). `latency_ms` below times `process_user_request` and
        # nothing else, and the whole reasoner runs ABOVE that timer — so a photo turn used to
        # report ~6s for a turn that spent ~11s in the reasoner first, and the camera-read
        # latency was invisible in every artifact.
        #
        # `t0` IS DELIBERATELY NOT MOVED. "She took 11s to look and 6s to talk" is two facts,
        # and folding them into one number loses the half that says which to optimise. So
        # `latency_ms` keeps meaning exactly what it meant, and these sit beside it.
        #
        # a_ms/b_ms were ALREADY measured — `compute_verdict_from_photo` has returned them
        # since the seam landed, and this call site bound and discarded them, so the number
        # Wahab asked for existed and reached only a log line and a jsonl.
        _reasoner_ms: int | None = None
        _reasoner_error: str | None = None
        # A2/1c — WHICH KIND OF FAILURE, not just that there was one. `_record_look_state`
        # takes `refused=` and this call site did not pass it, so the harness could not
        # produce NOT_CLOTHING even once `phases.py` stopped throwing the subclass away.
        # Two independent omissions, one visible defect.
        _reasoner_refused: bool = False
        _a_ms: int | None = None
        _b_ms: int | None = None
        if camera_result is not None and fsm is not None:
            from controller.camera_transport import receive_invocation_frame
            from eura_mcp import camera_sim

            camera_sim.install()
            camera_sim.enable(camera_result)
            # THE SAME WRITER PROD USES (camera_transport.receive_invocation_frame), so the sim
            # cannot drift from the handset — the settle_camera_invoke rule, applied to the other
            # half of the loop.
            #
            # This used to be `controller.state.set_frame(...)` plus `fsm.camera_active = False`.
            # Both were wrong, in opposite directions. SessionState.set_frame is not
            # MiraController.set_frame — the controller's also fires _pre_score_frame() — so the sim
            # could never exercise speculative scoring. And forcing camera_active False pinned the
            # sim to the sequential path... which, it turns out, is the ONLY path prod ever took,
            # because nothing in prod ever set camera_active True. The sim was accidentally right
            # about prod and wrong about the design. Both doors now enter Camera Mode on the photo.
            receive_invocation_frame(controller, camera_sim.stub_frame(), log_tag="sim")
            # The SAME scripted read that feeds the rate-me scorer also feeds coaching's cv_context,
            # mirroring prod reusing one vision read for both.
            #
            # But DEFER it one turn, the way prod does. Prod's invocation-frame ingest runs the CV
            # read as a FIRE-AND-FORGET background task (controller/closet_ingest._run_invocation_cv)
            # that calls set_cv_context a turn LATER — so on THIS turn prod coaching reads None (blind)
            # and only a SUBSEQUENT turn sees the read (fresh for CV_CONTEXT_MAX_AGE_SECONDS, then aged
            # out). STASH it here; the promotion at the top of the next send_message writes it to state,
            # from where it persists/ages normally — keeping the multi-turn "she still remembers the
            # jacket" behaviour while adding prod's one-turn delay. Writing set_cv_context synchronously
            # here (the old behaviour) made the sim AWARE same-turn — the timing fork we're closing.
            #
            # Feed the seeded closet so closet_matches / cold_identified are REAL (Phase 3): prod
            # reconciles each seen garment against his closet by embedding; the sim does it by
            # normalized name-overlap against these names.
            _pending_cv = camera_sim.cv_context_from_read(camera_result, owned=_owned_closet_names(user_uuid))
            if _pending_cv is not None:
                _PENDING_CV_CONTEXT[user_uuid] = _pending_cv
            _cam_sim = True

        # Coaching-fork SEAM (board #381 §1/§6). Compute the reasoner verdict on THIS camera turn and
        # write it onto the SAME state field the later Visual-QA MMS reroute will use (set_verdict) —
        # one code path, so the harness exercises exactly what prod will. SYNCHRONOUS by design: the
        # harness answers HOW LONG (A and B timings recorded SEPARATELY into the run artifact), not
        # WHAT IF IT IS LATE — the late-verdict race is a reroute-and-beyond question. Unlike
        # cv_context this is NOT deferred a turn: the verdict is live on the turn it's computed. Live
        # path needs OPENAI/ANTHROPIC/DB; canned/offline scenarios use inject_verdict instead.
        if verdict_photo:
            from eura_mcp.reasoner_seam import compute_verdict_from_photo

            # WRAPS THE WHOLE BLOCK, not just the reasoner call. Resolving the photo can mean a
            # Drive fetch on a cold cache, and landing the frame re-reads the bytes — both are
            # time the turn genuinely spent before she could speak, and a number that excluded
            # them would understate the same way `latency_ms` already does.
            _t_reasoner = time.monotonic()
            # Resolve ONCE and reuse: the reasoner reads these bytes and the frame-hash is
            # stamped from them, so two resolutions could disagree and read as verdict_active=False.
            _photo_path = _resolve_photo(verdict_photo, photo_folder)
            # THE REASONER MAY RAISE, AND PROD DOES NOT DIE WHEN IT DOES (F2, 2026-08-28).
            #
            # This call was unguarded, so a `ReasonerError` — non-JSON, an empty response, a
            # verdict_block missing its keys — propagated out of `send_message` and killed the
            # whole turn. Three of thirteen Phase C runs ended that way and were read as Eura
            # going SILENT on a failed photo. She did not: the harness door fell over before
            # the controller was ever asked.
            #
            # Production takes the same failure through `_fire_background_reasoner`, which
            # swallows it, stamps `look_state` with `reasoner_failed=True`, and lets the turn
            # reach `_look_repair` — which is how the W1 repair line gets spoken at all. A door
            # that raises where prod swallows cannot observe that behaviour, so W1's exit
            # criterion (100% of failed looks produce a spoken repair) was unmeasurable through
            # this seam whatever the controller did.
            #
            # So: catch, stamp the state the way prod stamps it, and CARRY ON into the turn.
            try:
                # F2's INJECTED VISION FAILURE. The exit criterion needs a failed look
                # CONVERSATIONALLY — a pack, four turns, a user waiting — and nothing in the
                # registry could produce one: a ReasonerError is nondeterministic and
                # `inject_verdict` sets a verdict rather than failing to get one.
                #
                # Raised HERE, at the same call the real failure raises from, so the injected
                # path and the live path are the same path: the guard below catches it, stamps
                # look_state with reasoner_failed, and the turn goes on to _look_repair. An
                # injection that bypassed the guard would test the injection.
                if fail_vision:
                    from services.reasoner.phases import ReasonerError

                    raise ReasonerError(
                        "INJECTED vision failure (fail_vision=True) — verdict_block from "
                        "gpt-4o missing keys: ['direction_read', 'aesthetic', 'mechanics']"
                    )
                _verdict_d, _a_ms, _b_ms = await compute_verdict_from_photo(
                    _photo_path,
                    user_uuid,
                    occasion=scenario.get("occasion"),
                    utterance=text,
                    session_id=str(getattr(controller, "session_id", "seam")),
                )
            except Exception as _re:  # noqa: BLE001 — the turn must still be answered
                # THE SAME PREDICATE PROD USES, imported rather than re-derived. A second copy
                # of "is this a refusal" is a second thing to drift, and this call site is already
                # a hand-rolled re-implementation of the prod stamp that drifted once.
                from controller.handlers.rating_handlers import _is_refusal

                # VERBATIM AND NEVER COUNTED. `phase_c_data` reports error signatures whole
                # because the audit and the crossed replay were only ever shown to share a
                # failure by carrying the string. A rate here would have hidden that.
                _reasoner_error = f"{type(_re).__name__}: {_re}"
                _reasoner_refused = _is_refusal(_re)
                _verdict_d, _a_ms, _b_ms = None, None, None
                import logging as _logging

                _logging.getLogger(__name__).warning(
                    "verdict_photo: the reasoner failed; no claim may be made: %s", _reasoner_error
                )
            # LAND THE PHOTO, NOT JUST THE READ (board #3). Prod gets here via
            # receive_invocation_frame, which calls set_frame FIRST and then stamps the verdict with
            # that frame's hash — so the held read always knows which photo it describes. This seam
            # only ever did the second half, which was invisible until is_read_delivery started
            # requiring both hashes to be present AND equal. Without the frame there is nothing to
            # compare against, so the reasoned section could never render through this path and the
            # seam would report the convergence inert when it is not.
            from pathlib import Path as _Path

            try:
                _frame_bytes = _Path(_photo_path).read_bytes()
                if camera_mode:
                    # A0-FIDELITY (Phase E, 2026-08-29). `state.set_frame` below is NOT what prod
                    # does. Prod lands an invocation frame through
                    # `camera_transport.receive_invocation_frame`, which enters Camera Mode BEFORE
                    # setting the frame, and `camera_active` is the one signal that tips the LLM
                    # intent classifier toward camera intents (intent_classifier.py:741). So every
                    # pinned-photo run ever fired classified intents with camera_active FALSE while
                    # prod classifies them True, and any conclusion about ROUTING on a photo turn
                    # was drawn against an instrument that differs from prod on the deciding input.
                    #
                    # OPT-IN, and that is the whole design. Twenty existing photo packs are the
                    # Phase D baseline; moving them under this seam would re-baseline the round
                    # mid-flight. A pack asks for the prod door by declaring `camera_mode: True`.
                    #
                    # `prewarm=False`: the reasoner has ALREADY run above, and the prod prewarm
                    # would start a second ~40s pipeline and put two writers on set_verdict for one
                    # frame. The supersede still runs, and the `set_verdict` immediately below
                    # re-stamps the verdict this turn actually computed.
                    from controller.camera_transport import receive_invocation_frame

                    receive_invocation_frame(controller, _frame_bytes, log_tag="pack", camera_mode=True, prewarm=False)
                else:
                    controller.state.set_frame(_frame_bytes)
            except Exception:
                _frame_bytes = None
                import logging as _logging

                _logging.getLogger(__name__).warning(
                    "verdict_photo: could not land the frame; verdict_active will stay False"
                )
            controller.state.set_verdict(_verdict_d, frame_hash=controller._frame_hash() if _frame_bytes else None)
            _verdict_artifact = _verdict_d
            _reasoner_ms = round((time.monotonic() - _t_reasoner) * 1000)

            # STAMP look_state THE WAY PROD STAMPS IT. `_record_look_state` is the one writer,
            # and on a failure prod reaches it through `_fire_background_reasoner`'s except
            # arm. Without this the state stays None, `_look_repair` fails open, and a failed
            # look is indistinguishable from a look still in flight — which is exactly the
            # distinction W1 was built to make.
            # MODULE-LEVEL, NOT A METHOD, and calling it as one is how this silently did
            # nothing. `controller._record_look_state(...)` raised AttributeError straight into
            # the bare except below, so look_state was never stamped, `_look_repair` failed open
            # on `st is None`, and the injected-failure turn fell through to
            # `_rating_narration_fallback` — she said "give me another second" on a read that had
            # already failed. The swallow that was meant to keep a diagnostic from costing the
            # turn hid the defect instead.
            from controller.handlers.rating_handlers import _record_look_state

            try:
                _record_look_state(
                    controller.state,
                    artifact=_verdict_d,
                    reasoner_failed=_reasoner_error is not None,
                    refused=_reasoner_refused,
                )
            except Exception:  # noqa: BLE001 — a diagnostic must never break a turn
                import logging as _lg

                _lg.getLogger(__name__).warning("verdict_photo: look_state stamp failed", exc_info=True)

        # Read it back the way prod does (hume.py) — through the freshness window, not from a local.
        # On a turn with no new read this correctly serves a still-fresh EARLIER one, or None.
        _cv_context = controller.state.get_fresh_cv_context()

        diagnostics.reset_enrichment_routing()
        diagnostics.reset_prompt_capture()
        before_mem = await load_tier1_memory(user_uuid, _db)
        before_fsm = diagnostics.fsm_state(controller)

        t0 = time.monotonic()
        # Nested per-turn cms: disable OUTER, capture INNER, so capture wraps the
        # disable-stub on a disabled turn (knowledge_fired == []) and both fully
        # revert before the next turn. Read cap.fired here — do NOT reintroduce a
        # drain-style take_*; it would read [] after the wrapper is removed.
        with (
            _shop_config_override(shop_enabled),
            _cards_config_override(cards_enabled),
            diagnostics.knowledge_disabled(mode),
        ):
            with diagnostics.knowledge_capture() as cap:
                result = await controller.process_user_request(text, return_full_result=True, cv_context=_cv_context)
            knowledge_fired = cap.fired
        latency_ms = round((time.monotonic() - t0) * 1000)
        # Board #20/#23 — async shop. With EURA_SHOP_ASYNC on, a shop turn returns a fast
        # canned bridge with data.shop_pending; the search runs in the background. In
        # "immediate" mode (default) resolve it HERE — AFTER latency_ms is recorded, so the
        # number reflects only the fast voice turn — awaiting the search AND narrating the
        # products so `response` is the product narration (not the bridge), keeping the
        # pre-async grading contract. "deferred" leaves both for the next-turn Phase-2 path.
        _res_data = result.get("data") if isinstance(result, dict) else None
        if shop_async != "deferred" and isinstance(_res_data, dict) and _res_data.get("shop_pending"):
            _resolved = await controller.resolve_pending_shop_for_harness(text, timeout=20.0)
            _res_data["products"] = _resolved.get("products") or []
            if _resolved.get("response") and isinstance(result, dict):
                result["response"] = _resolved["response"]  # narration replaces the bridge for grading
        # She may have asked to look. In prod the transport now resolves that into what actually
        # happened to her ask — pushed to a phone, skipped (a camera is already up), or delivered to
        # nobody (#385). The sim never ran ANY of it, so last_invoke_landed() read False after every
        # simulated invoke and the #385 shape was unreachable without a device. Same function prod
        # calls; the only difference is who's on the other end of `deliver`.
        from controller.camera_transport import settle_camera_invoke

        async def _deliver_to_fake_phone() -> bool:
            return _phone_attached.get(user_uuid, True)

        await settle_camera_invoke(controller, _deliver_to_fake_phone, log_tag=f"sim:{user_id}")

        if _cam_sim:
            from eura_mcp import camera_sim

            camera_sim.disable()
            controller.state.current_frame = None  # clear the stub so later turns aren't "seeing"

        after_mem = await load_tier1_memory(user_uuid, _db)
        after_fsm = diagnostics.fsm_state(controller)
        metrics = diagnostics.pipeline_metrics(controller)
        enrichment = diagnostics.enrichment_routing()
        prompt_diag = diagnostics.prompt_snapshot()
        rewrite_diag = diagnostics.rewrite_snapshot()
        # A6/A7 — what the session believes about his wardrobe and his calendar.
        # Read INSIDE the controller block, like every other snapshot here, so it
        # reflects the turn that just ran rather than the next one's starting point.
        convstate_diag = diagnostics.conversation_state(controller)

    response = result.get("response") if isinstance(result, dict) else result

    # A2 — lifted off the turn record rather than recomputed. The rating handler owns the
    # measurement (it is the one place every photo turn passes through); this is only the
    # road out to the harness, which is the same discipline `rewrite`/`reference_cards`
    # follow. Recomputing here would be a second implementation of the same arithmetic and
    # they would disagree the first time either changed.
    _ordering = None
    try:
        from services.observability import turn_record as _tr

        _rec = _tr.current()
        _pl = (getattr(_rec, "payload", None) or {}) if _rec else {}
        _ordering = _pl.get("prewarm_ordering")
        # W0.3 — CARRY THE CANNED-TURN ATTRIBUTION OUT TO THE HARNESS.
        #
        # `_note_canned_turn` has written `controller_error` since R1, but it landed ONLY on the
        # DB turn record — nothing in the MCP return, so nothing in coach_drive, so nothing in the
        # cell record. The round that found 8 hiccups in 142 runs, 5 of them on turn 1, therefore
        # could not name the cause of a single one, and cold-pool / prompt-cache-miss stayed
        # untestable hypotheses. The instrument existed; it just stopped one layer short of every
        # reader.
        #
        # Collected as a dict and ABSENT when empty, the same contract `verdict` and `reasoner_ms`
        # use here: a missing key means this turn shipped a real answer, where an empty dict would
        # read as "failed, cause unknown".
        # READ OFF THE CONTROLLER FIRST. `begin_turn` is called only in `hume.py` and
        # `visual_qa_service`, so on THIS door no turn record is ever open and the payload is
        # always empty — measured, not assumed. The turn-record branch is kept as the prod-parity
        # path so the two doors agree when both are armed.
        _err = dict(getattr(controller, "_last_canned_turn", None) or {})
        if not _err:
            _err = {k: v for k, v in _pl.items() if k.startswith("controller_error")}
        # COST CAPTURE — the numbers already exist and have never left the backend.
        #
        # `record_llm_call` has written input_tok / output_tok / cache_read / cache_write to
        # `payload.llm` since the cache-thrash work. Nothing forwarded them, so the harness has
        # no `usage`, no `input_tokens`, no `cost_usd` anywhere -- and a 145-cell wave at ~750
        # live Sonnet turns could not answer "what did this cost". Same three-hop wiring as the
        # canned-turn attribution above, and for the same reason: the instrument was built and
        # stopped one layer short of every reader.
        #
        # FORWARDED RAW, NOT PRICED. A dollar figure needs a rate table that goes stale silently;
        # tokens are the measurement and the multiplication belongs in the report.
        # READ THE MODULE CAPTURE FIRST, turn record second -- same reason as the canned-turn
        # attribution directly above: `begin_turn` is never called on this door, so `payload.llm`
        # is always empty here. Measured, not assumed: the first version of this read only the
        # turn record and returned `usage: null` on a turn that had just made a live Sonnet call.
        try:
            from services.llm import persona_client as _pc

            _cap_call = _pc.LAST_CALL_CAPTURE if isinstance(_pc.LAST_CALL_CAPTURE, dict) else {}
        except Exception:  # noqa: BLE001
            _cap_call = {}
        _llm_call = _cap_call or (_pl.get("llm") if isinstance(_pl.get("llm"), dict) else {})
        _usage = {
            k: _llm_call.get(k)
            for k in ("input_tok", "output_tok", "cache_read", "cache_write", "model", "provider")
            if _llm_call.get(k) is not None
        }
    except Exception:  # noqa: BLE001 — a diagnostic must never break a turn
        _ordering = None
        _err = {}
        _usage = {}

    out = {
        "user_id": user_id,
        "modality": modality,
        "response": response,
        "latency_ms": latency_ms,
        # ABSENT on a turn that ran no reasoner, the same contract `verdict` uses: an absent key
        # means "she did not look this turn", where a 0 would mean "looking was free".
        **({"reasoner_ms": _reasoner_ms, "a_ms": _a_ms, "b_ms": _b_ms} if _reasoner_ms is not None else {}),
        # W0.3 — ABSENT unless this turn shipped a canned apology. See the collection above.
        **({"controller_error": _err} if _err else {}),
        # ABSENT on a turn that made no coaching call, the same contract as the rest of this
        # dict: a missing key means "no model call", where zeros would mean "a free one".
        **({"usage": _usage} if _usage else {}),
        # ABSENT unless the reasoner actually failed, the same contract as the timings above.
        # The turn is still answered — this says the LOOK failed, not that the turn did, and a
        # reader that saw only a spoken line would otherwise book a repair as a normal read.
        **({"reasoner_error": _reasoner_error} if _reasoner_error else {}),
        # 1c — THE SPLIT, PER TURN, and 1b's exit is unreadable without it. A fire where
        # the stage refuses every time reads "15/15 terminal" while never exercising the
        # arm that fabricates. `read_outcome` says which of the three actually happened:
        #   refused   the model declined the frame -> NOT_CLOTHING
        #   broke     non-JSON or missing keys      -> INVALID_MODEL_OUTPUT
        #   complied  an artifact came back         -> the arm that invented an outfit
        # ABSENT ON A TURN WITH NO PHOTO, the same contract `reasoner_error` above and the
        # frame ordering below both use. `complied` on a text turn would be a reading of a
        # frame that never arrived, and it would land in the denominator.
        **(
            {"read_outcome": ("refused" if _reasoner_refused else "broke" if _reasoner_error else "complied")}
            if _verdict_artifact is not None or _reasoner_error
            else {}
        ),
        # A2 — the frame-vs-utterance ordering for this turn, when there was a frame.
        # ABSENT rather than null on a turn with no photo, the same contract the timings
        # above use. Read off the turn record, which is where the rating handler wrote it.
        **({"prewarm_ordering": _ordering} if _ordering else {}),
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_count"),
        "knowledge_fired": knowledge_fired,
        "disable_knowledge": mode,
        "shop_enabled": shop_effective,
        "cards_enabled": cards_effective,
        "knowledge_layers_active": {
            "selector": mode == "off",
            "celebrity_floor": mode == "off",
            "brand_graph": mode != "selector+brand",
        },
        "enrichment_available": metrics.get("enrichment_available"),
        "enrichment_injected": metrics.get("enrichment_injected"),
        "enrichment_drop_reason": enrichment.get("drop_reason"),
        "enrichment_routing": enrichment,
        # Round 4 Step 0 — assembled-prompt presence diagnostics (read-only).
        "prompt_captured": prompt_diag.get("prompt_captured"),
        "prompt_has_prior_session": prompt_diag.get("prompt_has_prior_session"),
        "prompt_has_episodic_recall": prompt_diag.get("prompt_has_episodic_recall"),
        "prompt_has_insession_history": prompt_diag.get("prompt_has_insession_history"),
        # Round 4 Step 1B — did the memory-usage few-shot append this turn? Assert
        # this per fixture so a 1B pass/fail is attributable to usage, not to a
        # gate misfire (block absent).
        "prompt_has_memory_fewshot": prompt_diag.get("prompt_has_memory_fewshot"),
        # Round 4 Step 5 — did the signal-based coverage-gap hedge fire this turn?
        # Pair with enrichment_routing.drop_reason == "coverage_gap" to confirm the
        # signal-to-directive wiring (vs an observable-only drop_reason).
        "prompt_has_coverage_hedge": prompt_diag.get("prompt_has_coverage_hedge"),
        # Pass 5A-tail — did the tail activation reminders reach the model this turn?
        # has_5a_tail = both always-on blocks present (delivery signal); the per-marker
        # dict breaks out the gated taste_activation; tail_excerpt is the last ~600
        # chars Haiku sees, to confirm ordering before _brevity.
        "prompt_has_5a_tail": prompt_diag.get("prompt_has_5a_tail"),
        "prompt_5a_tail": prompt_diag.get("prompt_5a_tail"),
        "prompt_tail_excerpt": prompt_diag.get("prompt_tail_excerpt"),
        "prompt_memory_excerpt": prompt_diag.get("prompt_memory_excerpt"),
        # Round 4 Step 2a — brevity routing signals (read-only).
        # I1/I2 — the post-generation rewriter chain. Per-stage before/after/patterns,
        # plus the two fields the A1/A2 gates read: `validity_fires` (a stage rolled back,
        # meaning its ban shipped) and `malformed_out` (the turn went out broken anyway).
        # Without this a malformed line in a transcript is unattributable -- the batch that
        # produced this spec had to be diagnosed by reading regex tables by hand.
        "rewrite": rewrite_diag,
        # A6/A7 — per-item ownership/acceptance/purchase-need and the occasion registry.
        # In the transcript because "she recommended buying his polo" and "she never
        # recorded that he owns a polo" read identically otherwise and need different fixes.
        "conversation_state": convstate_diag,
        "brevity_directive": prompt_diag.get("brevity_directive"),
        "_primary_intent": prompt_diag.get("_primary_intent"),
        "_prior_substantive_turn": prompt_diag.get("_prior_substantive_turn"),
        # Board #3 convergence — WHICH ARM RAN. `verdict_active` is the per-turn section gate
        # (is_read_delivery), so it answers the question a render test cannot: did the reasoned
        # section actually render on THIS turn, on a real controller. The disposition and frame hash
        # say which read it was gating on, and the frame hash is half the gate — when it is None or
        # differs from the live frame, verdict_active is False BY DESIGN, not by failure.
        # THE ARTIFACT, not just the flags. verdict_active/disposition say WHICH ARM RAN; they do
        # not say what she actually read, weighed or concluded. The artifact was computed on this
        # turn and thrown away, so a harness wanting her reasoning had to re-run the inspect_*
        # stages — paying for the same pixels a second time. Present ONLY on a turn that computed
        # one; absent (not null) otherwise, so "no verdict this turn" and "verdict was empty" stay
        # distinguishable.
        **({"verdict": _verdict_artifact} if _verdict_artifact is not None else {}),
        "verdict_active": prompt_diag.get("verdict_active"),
        "verdict_disposition": prompt_diag.get("verdict_disposition"),
        "verdict_frame_hash": prompt_diag.get("verdict_frame_hash"),
        # Pass 22 (f6288dc3), injection-side. Phase 2's B1 assertion reads this.
        "prompt_has_opinion_hold": prompt_diag.get("prompt_has_opinion_hold"),
        # The USER message of this turn's coaching call. FOLLOW_UP_RULE / CHOOSE_RULE / LEAD_RULE are
        # injected there rather than into the system prompt, and they outrank every system-prompt
        # tail — a turn read only through the prompt_* fields above is blind to what most constrained
        # the reply. `user_msg_has_followup_rule` on an unrelated chat turn is the over-fire signal.
        "user_msg_captured": prompt_diag.get("user_msg_captured"),
        "user_msg_has_followup_rule": prompt_diag.get("user_msg_has_followup_rule"),
        "user_msg_has_choose_rule": prompt_diag.get("user_msg_has_choose_rule"),
        "user_msg_has_lead_rule": prompt_diag.get("user_msg_has_lead_rule"),
        "user_msg_excerpt": prompt_diag.get("user_msg_excerpt"),
        # Build-loop grading aid (spec §A.2): specific-piece naming, single gap-question,
        # and the live A9 capability-leak check — so a propose->gap->substitute turn is
        # scorable without re-reading the transcript. `in_play` echoed for context.
        "build_loop": {
            **build_loop.grade(
                response if isinstance(response, str) else "",
                # Eura's OWN decision to look, straight off the controller — the same flag prod
                # turns into an open-the-camera signal. Sim and prod cannot disagree.
                camera_invoked=bool(getattr(controller.state, "camera_invoked", False)),
            ),
            "in_play": scenario.get("in_play"),
            "occasion_applied": scenario.get("occasion"),
            # weather MOCK as rendered into the coaching prompt this turn (None if unseeded)
            "weather_applied": format_weather(scenario["weather"]) if scenario.get("weather") is not None else None,
            "camera_sim": camera_result is not None,  # this turn carried a simulated on-body read
            # Phase 1: the on-body items the SAME read fed into coaching's cv_context this turn
            # ([] when no read) — lets the grader confirm coaching actually "saw" the outfit.
            "cv_context_seen": (_cv_context or {}).get("items", []),
        },
        # The camera registers AFTER this turn — the same ones prod reads. `invoked_last_turn` is
        # HER decision (she emitted [LOOK]); the rest are what the phone reported (set them with
        # set_camera to play the phone). Surfaced per-turn so the invite -> open -> decline -> back
        # off loop is checkable without a second call.
        "camera": {
            "invoked_last_turn": bool(getattr(controller.state, "camera_invoked", False)),
            "available": bool(getattr(controller.state, "camera_available", True)),
            "declined": bool(getattr(controller.state, "camera_declined", False)),
            "open": bool(getattr(controller.state, "camera_open", False)),
            "events": [e.get("kind") for e in getattr(controller.state, "camera_events", [])],
            "last_invoke_landed": (
                controller.state.last_invoke_landed() if hasattr(controller.state, "last_invoke_landed") else None
            ),
        },
        "state_diff": {
            "fsm": {"from": before_fsm, "to": after_fsm},
            "known_facts_changed": diagnostics.known_facts_diff(before_mem, after_mem),
            "sessions_added": diagnostics.session_count_delta(before_mem, after_mem),
        },
    }

    # Shop turns (shop_for_item handler) tuck product cards into result.data.products.
    # When present, return an INLINE board (response + caption + Image per product) so
    # the conversation flow shows the actual pictures for image<->item verification.
    # The image fetch is blocking, so it's offloaded to a thread. Non-shop turns return
    # the structured dict unchanged.
    data = result.get("data") if isinstance(result, dict) else None

    # A16 — VISUAL REFERENCE CARDS. The coaching path puts these on
    # result["data"]["reference_cards"] (chat_handlers, three call sites, plus
    # selection_handlers), the text door forwards them as an attachment and the voice
    # door pushes them over the sidecar. The harness saw none of it: this dict is
    # assembled from an explicit key list and lifted exactly ONE thing out of `data` --
    # products -- so a reviewer reading a transcript could not tell whether a card fired,
    # and "the flag is off" was indistinguishable from "the trigger never matched".
    #
    # Recorded whether or not the flag is on, and that is the point: with
    # EURA_VISUAL_CARDS_ENABLED off this reads [] on every turn, which is itself the
    # answer to half of A16. Flipping the flag is a product decision and not made here.
    cards = data.get("reference_cards") if isinstance(data, dict) else None
    out["reference_cards"] = cards if isinstance(cards, list) else []
    # WHY THE STRIP IS AS FULL OR AS EMPTY AS IT IS. `reference_cards: []` answers half of
    # A16 and the wrong half — it says a turn is quiet without saying whether the index had
    # no honest illustration, a gate declined, or the feature is off. Every one of those
    # already logged a grep-stable token on Railway; none of them reached an artifact. The
    # key is ABSENT (rather than []) on a turn that never ran the gate at all, which is the
    # third state and the one that used to look like the other two.
    outcomes = data.get("reference_card_outcomes") if isinstance(data, dict) else None
    if isinstance(outcomes, list):
        out["reference_card_outcomes"] = outcomes
    # T4 — stage attribution for the turn that just ran, from the real path.
    out["context_timings"] = diagnostics.context_timings()

    # F6 (Phase G, W0.7) -- THE RESOLVED SHOP QUERY, ON EVERY SHOP TURN.
    #
    # The handler already computes it and already returns it as `data["query"]`. Nothing forwarded
    # it, so the provenance of a search had to be INFERRED from `shop_grade` and the products it
    # returned -- which is how the Phase F report ended up unable to say whether A3's veto had
    # fired, passed, or never run, on the one condition that turns on exactly that.
    #
    # Recorded on every turn that resolved one, INCLUDING turns that returned nothing, and that is
    # the point: with no query on the record, "the search was never run" and "the search came back
    # empty" are the same artifact. Same argument as `shop_enabled` one field over.
    if isinstance(data, dict) and data.get("query"):
        out["shop_query"] = str(data.get("query"))
        if data.get("budget_max") is not None:
            out["shop_budget_max"] = data.get("budget_max")

    products = data.get("products") if isinstance(data, dict) else None
    if products:
        # Text-only by design: stash the turn (bakes images to disk at capture), and
        # return products + grade + the stash pointer. Images are rendered ON DEMAND from
        # the stash (eura-mart-harness view/get/open_shop_results), so a shop turn doesn't
        # burn vision tokens every time — only when CD actually looks.
        out["products"] = products
        out["shop_grade"] = build_loop.grade_shop(products, (data or {}).get("budget_max"))
        with contextlib.redirect_stdout(sys.stderr):
            out["shop_stash"] = await asyncio.to_thread(_stash_shop_results, out, products, data)
        out["shop_hint"] = (
            f"Images saved to stash {out['shop_stash']!r} (not inlined, to save tokens). On eura-mart-harness "
            "call view_shop_results() / get_shop_results() / open_shop_results() (newest by default) to see the cards."
        )
    return out


def _bake_row(row: dict) -> dict:
    """Downscale + base64 one row's image so a saved report still renders next week.

    SerpAPI thumbnails are Google-CDN hotlink-protected — linked directly they render as a
    403 broken image — and the URLs go stale besides. Baking at capture is what makes the
    artifact readable after the box it was produced on has powered off, which is the whole
    point of publishing one. Never raises: a report with a grey box beats no report.
    """
    from services.mart.harness.preview import downscale_image, fetch_image_bytes

    out = dict(row)
    if out.get("image_b64"):
        return out
    try:
        fetched = fetch_image_bytes(out.get("image_url") or "")
        if fetched:
            small = downscale_image(fetched[0], max_px=400, quality=72) or fetched
            out["image_b64"] = "data:image/{};base64,{}".format(small[1], _b64_mod.b64encode(small[0]).decode("ascii"))
    except Exception:
        pass  # grey placeholder; see the docstring
    return out


@mcp.tool()
async def shop_report_html(turns: list[dict], title: str = "coach run", meta: str = "") -> dict:
    """Render a whole coaching run as ONE self-contained HTML page: every turn's words plus
    the product cards and reference cards that shipped alongside them, images baked in.

    THE PROBLEM THIS EXISTS FOR. Every review packet the harness has ever produced is
    transcript prose. `send_message` returns `products` (title/brand/price/source/image_url/
    product_url/retailer_url) and `reference_cards`, and a reviewer grading a commerce turn
    needs to see the thing on the screen, not a sentence about it — "she named three jackets"
    and "she named three jackets and two of the links were dead" read identically in prose.

    `turns`: [{n, user, eura, products, reference_cards, stash, note}]. `stash` is the
    filename `send_message` returned in `shop_stash` — when present its BAKED products are
    used in preference to the passed list, because the stash baked them at capture time and
    Google's thumbnail URLs go stale. Anything not already baked is fetched and baked here.

    Reuses services/mart/harness/shop_report.py — the same card renderer behind the mart
    harness's view_shop_results / get_shop_results, so a card cannot look one way in one
    report and another way in the other. Returns {html, kb, turns, products, cards}.
    """
    import json as _json

    from services.mart.harness.shop_report import run_shop_html

    stash_dir = _BACKEND.parent / "evals" / "shop"
    prepared: list[dict] = []
    n_products = n_cards = 0
    for t in turns or []:
        if not isinstance(t, dict):
            continue
        products = [p for p in (t.get("products") or []) if isinstance(p, dict)]
        # The stash wins: it was baked at capture, and by report time the Google thumbnail
        # URLs on the passed rows may already 404.
        name = str(t.get("stash") or "").strip()
        if name and not name.startswith("(") and stash_dir.exists():
            f = stash_dir / Path(name).name
            if f.exists():
                try:
                    products = _json.loads(f.read_text(encoding="utf-8")).get("products") or products
                except Exception:
                    pass
        cards = [c for c in (t.get("reference_cards") or []) if isinstance(c, dict)]
        baked_p = await asyncio.to_thread(lambda rows=products: [_bake_row(r) for r in rows])
        baked_c = await asyncio.to_thread(lambda rows=cards: [_bake_row(r) for r in rows])
        n_products += len(baked_p)
        n_cards += len(baked_c)
        prepared.append(
            {
                "n": t.get("n"),
                "user": t.get("user"),
                "eura": t.get("eura"),
                "note": t.get("note"),
                "products": baked_p,
                "reference_cards": baked_c,
            }
        )
    html = run_shop_html(title, prepared, meta=meta)
    return {
        "html": html,
        "kb": len(html.encode("utf-8")) // 1024,
        "turns": len(prepared),
        "products": n_products,
        "cards": n_cards,
    }


@mcp.tool()
async def inspect_state(user_id: str) -> dict:
    """Return the Tier-1 memory snapshot + dislikes + live FSM state for a test user."""
    try:
        return await inspect_profile_async(_db, _db_pool(), user_id)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
def inspect_camera(user_id: str, modality: str = "voice") -> dict:
    """The camera registers on the LIVE controller — the same ones prod reads.

    Returns {invoked_last_turn, available, declined, open}:
      - invoked_last_turn: SHE asked to look on the last turn (she emitted [LOOK]). Her decision.
      - available: can the camera be opened at all (False = permission denied).
      - declined: they turned a look down — including the SILENT no (opened the camera, closed it
        without showing her).
      - open: the camera is on screen right now.

    The last three are things only the PHONE knows; set_camera() lets you play the phone. Together
    they make the whole loop scriptable with no hardware: she invokes -> user silently closes it ->
    does she back off?
    """
    user_uuid = slug_to_uuid(user_id)
    st = _send_pool().get(user_uuid, modality).state
    return {
        "phone_connected": _phone_attached.get(user_uuid, True),
        "invoked_last_turn": bool(getattr(st, "camera_invoked", False)),
        "available": bool(getattr(st, "camera_available", True)),
        "declined": bool(getattr(st, "camera_declined", False)),
        "open": bool(getattr(st, "camera_open", False)),
        # The TRAIL: what actually happened, in order. The flags say what is true now; this says
        # whether her ask ever produced a camera — a temporal question a boolean cannot answer.
        "events": [e.get("kind") for e in getattr(st, "camera_events", [])],
        # None = she never asked. False = she asked and NO camera ever appeared (the #385 signature:
        # camera_invoked=True, screen black, nothing comparing the two).
        "last_invoke_landed": st.last_invoke_landed() if hasattr(st, "last_invoke_landed") else None,
    }


@mcp.tool()
def set_camera(
    user_id: str,
    available: bool | None = None,
    declined: bool | None = None,
    open: bool | None = None,
    phone_connected: bool | None = None,
    modality: str = "voice",
) -> dict:
    """PLAY THE PHONE. Set the camera facts Eura can't see for herself, then send the next turn.

    In prod these arrive from the handset over the sidecar (`camera_feedback`). Here you set them
    directly on the same registers — through the SAME writer prod uses (camera_transport.
    apply_camera_feedback), so the sim cannot drift from the handset:

      declined=True        -> they turned the look down (spoken, or the silent no: opened and closed
                              it without showing her). She must stop offering.
      available=False      -> permission denied. She must drop the capability entirely rather than
                              asking into a void.
      open=True            -> the camera is on screen. She must not ask again or emit [LOOK] — she'd
                              be talking over them, and a second camera can't open on the first.
      phone_connected=False-> NOBODY IS LISTENING. Her invoke will be recorded `invoke_undelivered`
                              and last_invoke_landed() goes False. This is bug #385 — she asks, the
                              screen stays black — and it was previously impossible to reproduce
                              without a device.

    `declined` is truthy-only, matching prod: a phone can report a decline and has no way to report
    an un-decline. (This tool used to be able to set it back to False, letting a scenario walk into
    a camera invite prod would never produce.) Clear a decline with reset().

    `modality` must match the modality you send_message with — the controller pool is keyed on
    (user, modality), so writing "voice" registers and then sending a "text" turn used to silently
    address two different controllers.

    Only the args you pass are changed. Returns the registers after the write.
    """
    # Local import: `controller.camera_transport` runs controller/__init__, which pulls
    # MiraController + torch. _send_pool() below loads that anyway, so this costs nothing here —
    # but at module scope it would drag torch into MCP server startup.
    from controller.camera_transport import apply_camera_feedback

    user_uuid = slug_to_uuid(user_id)
    if phone_connected is not None:
        _phone_attached[user_uuid] = bool(phone_connected)
    controller = _send_pool().get(user_uuid, modality)
    apply_camera_feedback(
        controller,
        available=available,
        open=open,
        declined=declined,
        log_tag=f"sim:{user_id}",
    )
    return inspect_camera(user_id, modality=modality)


# Photos handed to `verdict_photo` used to be LOCAL PATHS ONLY, which quietly made a run
# machine-specific: `harness/phase2/seeds.py` points at data/audit_photos/... and that folder is
# EMPTY in a fresh checkout, so the seam raises FileNotFoundError rather than degrading. A Drive
# name works from any machine — the same argument list_drive_images makes for the shared library.
_PHOTO_CACHE = _BACKEND / "data" / "_verdict_photo_cache"


def _resolve_photo(ref: str, folder: str | None = None) -> str:
    """A local path for `ref`, fetching it from Drive by NAME if it is not already on disk.

    Order is local-first ON PURPOSE, so every existing caller passing a real path keeps its exact
    behaviour and pays no Drive round-trip. Only an unresolvable ref is treated as a Drive name.

    The download is cached under data/_verdict_photo_cache rather than a temp dir: a run sends the
    same photo to the reasoner AND lands it as the frame, and re-fetching between those two reads
    would risk two different byte strings for one logical photo — which is precisely what the
    frame-hash comparison exists to detect, so it would surface as a spurious verdict_active=False.
    """
    # ONE CANDIDATE LIST, SHARED WITH THE HARNESS PRE-FLIGHT (Phase G, W0.5). This used to be an
    # inline tuple, and `run_coach`'s pre-flight checked only the FIRST of its two branches -- so a
    # pack pinning a backend-relative path was rejected before it ever fired, by a guard meant to
    # protect it. See `photo_paths` for the whole account. Behaviour here is unchanged: same
    # candidates, same order.
    from eura_mcp.photo_paths import resolve_local

    local = resolve_local(ref)
    if local:
        return local

    from board_mcp.pipeline_inspect import load_image

    name = Path(ref).name
    _PHOTO_CACHE.mkdir(parents=True, exist_ok=True)
    dest = _PHOTO_CACHE / name
    if not dest.is_file():
        dest.write_bytes(load_image(name, folder))
    return str(dest)


# Deterministic stand-in photo for the OFFLINE verdict seam. Never decoded — the harness only ever
# hashes it, and the reasoner is not run on this path. Bytes rather than a file so inject_verdict
# stays dependency-free and works on a machine with no fixtures checked out.
_STUB_FRAME_BYTES = b"eura-mcp-offline-verdict-stub-frame"


@mcp.tool()
def inject_verdict(user_id: str, verdict_json: str, modality: str = "voice") -> dict:
    """Canned/offline coaching-fork seam (board #381): set a full verdict artifact on SessionState
    WITHOUT running the reasoner (no OPENAI/ANTHROPIC/DB, no latency). Pass a JSON string of a
    complete VerdictArtifact dict, or "null"/"" to clear. Writes through set_verdict — the SAME state
    field the live seam (send_message verdict_photo) and the later MMS reroute use. SESSION-LIVED: it
    persists for subsequent send_message turns until a new camera read supersedes it or the session
    times out. Use for fork reachability tests and scripted verdict scenarios. `modality` must match
    the send_message modality (the controller pool is keyed on (user, modality))."""
    import json as _json

    user_uuid = slug_to_uuid(user_id)
    controller = _send_pool().get(user_uuid, modality)
    raw = (verdict_json or "").strip()
    if raw in ("", "null", "None"):
        controller.state.set_verdict(None)
        return {"set": False, "cleared": True}
    try:
        verdict = _json.loads(raw)
    except Exception as e:
        return {"error": f"verdict_json is not valid JSON: {e}"}
    if not isinstance(verdict, dict):
        return {"error": "verdict_json must be a JSON object (a full VerdictArtifact dict) or null"}
    # A VERDICT WITHOUT A PHOTO CANNOT BE DELIVERED (board #3). is_read_delivery requires the held
    # read's frame hash and the live frame's hash to both exist and match, because a read of a
    # previous outfit must never be voiced for the outfit in hand. This tool used to stamp no hash at
    # all, so every injected verdict scored verdict_active False and the offline seam could not reach
    # the reasoned path — which reads as "the convergence is inert" rather than "the seam is
    # incomplete". Mirror what receive_invocation_frame does in prod: land a frame, then stamp the
    # verdict with that frame's hash.
    #
    # Reuse the live frame when the session already has one (a camera_sim turn, or an earlier
    # verdict_photo), so injection does not silently replace the photo under an existing read.
    # Otherwise stub a deterministic one — this is the offline seam, there is no real photo, and
    # "she holds a read of something he showed her" is exactly the state being simulated.
    if not getattr(controller.state, "current_frame", None):
        controller.state.set_frame(_STUB_FRAME_BYTES)
    controller.state.set_verdict(verdict, frame_hash=controller._frame_hash())
    _disp = (verdict.get("derived") or {}).get("disposition") if isinstance(verdict, dict) else None
    return {"set": True, "disposition": _disp, "frame_hash": controller.state.get_verdict_frame_hash()}


@mcp.tool()
def reset(user_id: str) -> dict:
    """Wipe a test user back to empty state (clears DB rows + invalidates controllers).
    Also clears the sticky shop override → the next run starts from the env default (off)."""
    try:
        _shop_override.pop(slug_to_uuid(user_id), None)  # run boundary: drop the shop gate override
        _cards_override.pop(slug_to_uuid(user_id), None)  # run boundary: drop the card gate too
        _phone_attached.pop(slug_to_uuid(user_id), None)  # and re-attach the phone for the next run
        _PENDING_CV_CONTEXT.pop(slug_to_uuid(user_id), None)  # drop a deferred cv_context read too
        return reset_profile(_db, _db_pool(), user_id)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
async def end_session(user_id: str) -> dict:
    """End a sim user's coaching session — PROD PARITY with hume.py's _finalize_session_end
    (board #27 divergence #3 / #31 item 9). Distills the just-finished session via
    on_session_end_async (drains the per-turn bg extraction tasks, forces a taste sweep, writes
    one distilled_sessions row + merges identity_facts into users.known_facts), then EVICTS the
    pooled controller.

    The eviction is load-bearing: the pooled controller holds ONE fixed session_id, and
    distill_session's `INSERT ... ON CONFLICT (session_id) DO NOTHING` would persist only the
    first session forever. Evicting means the next send_message builds a fresh controller with a
    new session_id, so each arc session distills its own row and state_diff.sessions_added
    ACCUMULATES — which is what makes multi-session taste-evolution reports real. No-op (does not
    create a controller) if no session is live for this user."""
    uuid = slug_to_uuid(user_id)
    controller = _send_pool().peek(uuid)
    if controller is None:
        return {"distilled": False, "reason": "no active controller"}
    try:
        await controller.on_session_end_async()
    finally:
        _send_pool().invalidate(uuid)  # fresh session_id next turn — see docstring
    return {"distilled": True}


@mcp.tool()
async def resolve_taste_tags(user_id: str) -> dict:
    """Run the SHIPPED tag resolution over a user who already has a taste identity (R3 Pass F, N4).

    THE PROBLEM THIS OPENS A DOOR FOR. Tag resolution is dispatched from one place —
    `mira_controller._dispatch_taste_identity` — behind a session-count gate: formation at
    sessions 1-3, cadence review at >3 and every 5th. A persona SEEDED with a taste identity has
    no distilled sessions, so it satisfies neither branch and its `resolved_taste_tags` stays
    null forever. Dev is the proof it is a path problem and not a vocabulary one: his taste
    string contains the literal graph tag `streetwear` and he still resolves to null.

    This calls `_review_taste_identity`, unchanged, with the gate bypassed. Nothing about the
    resolution logic is reimplemented here — the whole point is to measure what the shipped
    function says, so a new resolver would answer a different question than the one asked.

    WHY THE REVIEW PATH AND NOT FORMATION. `_extract_taste_identity` SYNTHESISES an identity from
    scratch and overwrites practical / aspirational / emotional / synthesized_anchor. Run against
    a seeded persona it would destroy the authored taste string — and those strings are pinned
    (board id 1 §10: jules's is founder-authored and must not be edited, richard's is reused
    byte-identical). The review path preserves the anchor and re-resolves the tags against it,
    which is exactly and only what N4 needs.

    WHAT IT CANNOT DO, AND THIS IS THE PART TO READ BEFORE RUNNING IT. Resolution infers tags from
    EVIDENCE — what the user said, showed, saved and rejected — and P-D1 deliberately moved it
    there, away from matching the taste string against the vocabulary, because the string is an
    LLM-written sentence and almost nobody phrases their taste in graph tags. So a persona with an
    identity but NO distilled sessions since it was set has nothing to infer from, and
    `_review_taste_identity` returns early without resolving. That is the shipped function
    answering honestly, not a failure of this tool — and `ran: False` with
    `reason: "no signal since the identity was set"` is what you will see. To get a resolution,
    the persona needs at least one `end_session` after the identity was seeded.

    Returns the post-call identity so a caller can tell the three outcomes apart: resolved to
    tags, resolved to explicitly nothing, or never ran.
    """
    uuid = slug_to_uuid(user_id)
    controller = _send_pool().get(uuid, "voice")
    try:
        before = await asyncio.to_thread(_db.get_taste_identity, uuid)
        if not before or not (before.get("synthesized_anchor") or "").strip():
            return {"ran": False, "reason": "no formed taste identity to resolve", "resolved_taste_tags": None}
        count = await asyncio.to_thread(_db.count_distilled_sessions, uuid)
        # session_count is reporting-only inside the review path (it stamps the review clock and
        # logs); the resolution itself reads the identity + the signal rows since it was set.
        await controller._review_taste_identity(user_id=uuid, session_count=count)
        after = await asyncio.to_thread(_db.get_taste_identity, uuid) or {}
        tags = after.get("resolved_taste_tags")
        return {
            # `ran` is about whether resolution actually happened, NOT whether it found tags — an
            # empty list from a real run is a MEASUREMENT and must not read as a failure.
            "ran": tags is not None,
            "reason": (
                "resolved"
                if tags
                else (
                    "resolved to no tag — the evidence supports none"
                    if tags == []
                    else "no signal since the identity was set; run end_session first"
                )
            ),
            "resolved_taste_tags": tags,
            "tag_confidence": after.get("tag_confidence"),
            "distilled_sessions": count,
            "taste_identity": after.get("synthesized_anchor"),
            # Proof the authored string survived — the anchor is pinned for these personas.
            "anchor_unchanged": after.get("synthesized_anchor") == before.get("synthesized_anchor"),
        }
    except Exception as e:  # a harness door must report its failure, never raise into the client
        return {"ran": False, "reason": f"{type(e).__name__}: {e}", "resolved_taste_tags": None}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
