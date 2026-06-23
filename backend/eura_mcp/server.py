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
import contextlib
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP, Image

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
) -> dict:
    """Seed a synthetic test user, then return the seeded state for confirmation.

    user_id: readable slug, MUST start with 'test_' (e.g. 'test_preppy_01').
    taste_identity: dict written to users.taste_identity (clean overwrite).
    known_facts: NESTED spec shape — {identity:{}, preferences:[], life_context:[], rejections:[]}.
                 Routed per the verified destination table (rejections -> dislikes_constraints, etc.).
    sessions_summary: optional list of prior-session summaries (distilled_sessions rows).
    lifecycle_state: optional INERT placeholder (no DB column yet; not read by coaching).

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
        )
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


def _shop_board(out: dict, products: list, data: dict) -> list:
    """Render a shop turn's products INLINE so the conversation flow shows Eura's
    response + the actual product pictures (caption + Image) for image<->item
    verification. Each caption carries the clickable product URL; the header carries
    the machine-checkable shop_grade (count / all-have-image / all-have-url /
    in-budget) as evidence under CD's visual call. Mirrors mart_mcp's preview board;
    a product whose image can't be fetched still contributes its caption + URL."""
    from eura_mcp import build_loop
    from services.mart.harness.preview import fetch_image_bytes

    query = (data or {}).get("query")
    budget = (data or {}).get("budget_max")
    shop = build_loop.grade_shop(products, budget)
    header = (
        f"{out.get('response') or ''}\n\n"
        f"[shop turn] query={query!r} budget={budget} intent={out.get('intent')} latency={out.get('latency_ms')}ms\n"
        f"shop_grade: count={shop['count']} all_have_image={shop['all_have_image']} "
        f"all_have_url={shop['all_have_url']} all_in_budget={shop['all_in_budget']} brands={shop['brands']}\n"
        f"stash: {out.get('shop_stash')}  (eura-mart-harness: view_shop_results / get_shop_results / open_shop_results)"
    )
    board: list = [header]
    for i, p in enumerate(products, 1):
        board.append(
            f"{i}. {(p.get('title') or '')[:70]} | {p.get('brand') or '?'} | "
            f"{p.get('price') or '?'} | {p.get('source') or '?'}\n"
            f"   url: {p.get('product_url') or '?'}"
        )
        fetched = fetch_image_bytes(p.get("image_url") or "")
        if fetched:
            board.append(Image(data=fetched[0], format=fetched[1]))
    return board


# structured_output=False: shop turns return an inline board that includes FastMCP
# `Image` content blocks. With a structured (dict-typed) return, FastMCP builds an
# output_model and `model_dump(mode="json")` the result — which can't serialize an
# Image and raises PydanticSerializationError (board #124). Forcing unstructured
# routes the return through _convert_to_content, which renders str + Image as content
# blocks; a plain-dict turn still serializes fine. Mirrors mart_mcp's image tools.
@mcp.tool(structured_output=False)
async def send_message(
    user_id: str,
    text: str,
    modality: str = "voice",
    disable_knowledge: str = "off",
    camera_result: str | list | dict | None = None,
) -> dict | list:
    """Send a turn through the real MiraController and return response + diagnostics.

    SHOP TURNS: when the turn routes to shop_for_item (live product search), the
    handler tucks product cards into result.data.products and this tool returns an
    INLINE board instead of the dict — Eura's response, then each pick's caption +
    IMAGE — so you can verify image<->item match inside the conversation flow. The
    structured products are also on out['products']. Every other turn returns the
    usual diagnostics dict unchanged.

    camera_result (build-loop camera SIMULATION): a SCRIPTED on-body read, fed into the
    real analyze/rate path with no camera and no CV. Pass free text ("black tee tucked
    into burgundy pants, top runs long and a little baggy") for a neutral read, or a dict
    {score, reasoning, strengths, improvements} to script a good/bad verdict. Mechanism:
    stubs a fresh frame so the rating frame-gate passes, then a test-only monkeypatch of
    the scorer returns this read instead of running vision; restored after the turn. Pair
    with a "how's this look?"-style `text` so the turn routes to analyze_outfit. Use it to
    run Eura's invite -> see -> verdict loop. Independent of the `camera_invite` signal.

    Return (reconstructed read-only; no controller edits). Includes, IN ADDITION to
    response / latency_ms / intent / knowledge_count / knowledge_fired / state_diff:
      - `build_loop`: {proposed_items, named_specific, asked_gap,
        camera_invite{invited,soft}, capability_leak, in_play, occasion_applied, camera_sim}
        — the per-turn build-loop grading block.
      - `brevity_directive` and `prompt_has_prior_session/episodic_recall/insession_history/
        memory_fewshot` — prompt-assembly diagnostics ("why").
    (These are present in the dict even though the brief list above is shorter.)

    disable_knowledge (B1 on/off diff): "off" (default), "selector" (zero the
    knowledge selector + celebrity-framework floor), or "selector+brand" (also
    zero brand-graph detection). Unknown values coerce to "off". Patches the
    knowledge layer per-turn at the MCP layer — the live controller path is
    untouched.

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

    # The coaching turn can print to stdout; keep it off the MCP protocol stream.
    with contextlib.redirect_stdout(sys.stderr):
        controller = _send_pool().get(user_uuid, modality)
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

        # Build-loop camera SIMULATION (test-only): feed a SCRIPTED on-body read into the
        # real analyze/rate path for THIS turn — no camera, no CV. Stub a fresh frame so the
        # rating frame-gate passes and it takes the camera-OFF sequential route to the
        # (monkeypatched) scorer, which returns the scripted read. Restored after the turn.
        _cam_sim = False
        if camera_result is not None and fsm is not None:
            from eura_mcp import camera_sim

            camera_sim.install()
            camera_sim.enable(camera_result)
            controller.state.set_frame(camera_sim.stub_frame())
            fsm.camera_active = False  # force the sequential scorer path, not the parallel camera-active one
            _cam_sim = True

        diagnostics.reset_enrichment_routing()
        diagnostics.reset_prompt_capture()
        before_mem = await load_tier1_memory(user_uuid, _db)
        before_fsm = diagnostics.fsm_state(controller)

        t0 = time.monotonic()
        # Nested per-turn cms: disable OUTER, capture INNER, so capture wraps the
        # disable-stub on a disabled turn (knowledge_fired == []) and both fully
        # revert before the next turn. Read cap.fired here — do NOT reintroduce a
        # drain-style take_*; it would read [] after the wrapper is removed.
        with diagnostics.knowledge_disabled(mode):
            with diagnostics.knowledge_capture() as cap:
                result = await controller.process_user_request(text, return_full_result=True)
            knowledge_fired = cap.fired
        latency_ms = round((time.monotonic() - t0) * 1000)
        if _cam_sim:
            from eura_mcp import camera_sim

            camera_sim.disable()
            controller.state.current_frame = None  # clear the stub so later turns aren't "seeing"

        after_mem = await load_tier1_memory(user_uuid, _db)
        after_fsm = diagnostics.fsm_state(controller)
        metrics = diagnostics.pipeline_metrics(controller)
        enrichment = diagnostics.enrichment_routing()
        prompt_diag = diagnostics.prompt_snapshot()

    response = result.get("response") if isinstance(result, dict) else result

    out = {
        "user_id": user_id,
        "modality": modality,
        "response": response,
        "latency_ms": latency_ms,
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_count"),
        "knowledge_fired": knowledge_fired,
        "disable_knowledge": mode,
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
        "brevity_directive": prompt_diag.get("brevity_directive"),
        "_primary_intent": prompt_diag.get("_primary_intent"),
        "_prior_substantive_turn": prompt_diag.get("_prior_substantive_turn"),
        # Build-loop grading aid (spec §A.2): specific-piece naming, single gap-question,
        # and the live A9 capability-leak check — so a propose->gap->substitute turn is
        # scorable without re-reading the transcript. `in_play` echoed for context.
        "build_loop": {
            **build_loop.grade(response if isinstance(response, str) else ""),
            "in_play": scenario.get("in_play"),
            "occasion_applied": scenario.get("occasion"),
            # weather MOCK as rendered into the coaching prompt this turn (None if unseeded)
            "weather_applied": format_weather(scenario["weather"]) if scenario.get("weather") is not None else None,
            "camera_sim": camera_result is not None,  # this turn carried a simulated on-body read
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
    products = data.get("products") if isinstance(data, dict) else None
    if products:
        out["products"] = products  # also expose structured, for programmatic checks
        with contextlib.redirect_stdout(sys.stderr):
            # Stash first (bakes images at capture), then render the live inline board.
            out["shop_stash"] = await asyncio.to_thread(_stash_shop_results, out, products, data)
            return await asyncio.to_thread(_shop_board, out, products, data)
    return out


@mcp.tool()
async def inspect_state(user_id: str) -> dict:
    """Return the Tier-1 memory snapshot + dislikes + live FSM state for a test user."""
    try:
        return await inspect_profile_async(_db, _db_pool(), user_id)
    except ProfileError as e:
        return {"error": str(e)}


@mcp.tool()
def reset(user_id: str) -> dict:
    """Wipe a test user back to empty state (clears DB rows + invalidates controllers)."""
    try:
        return reset_profile(_db, _db_pool(), user_id)
    except ProfileError as e:
        return {"error": str(e)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
