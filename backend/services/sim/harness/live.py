"""Live wiring — build a real Episode against the actual stack (founder-run smoke ONLY).

This is the ONE place that imports the heavy/live seams: the eura_mcp tools (real MiraController +
DB), the CV capture deps (`closet_ingest._build_ingest_deps` — LocalSegmenter + FashionCLIP +
closet_db), `build_blended_feed`, and `DbProfileReader`. It is imported by the CLI + the live smoke,
NEVER by the offline unit tests (importing it pulls torch + a DB connection).

Everything below is a thin adapter from the persona/seam contract to the live functions; the graded
logic all lives in the offline-tested modules.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# CD #294 fix (c): the SANDBOX's looks live under services/mart/harness/fixtures/, NOT
# data/eura_mart_looks.json — respecting the #270 ownership rule (Marcus authorized this fixture
# copy on #291). Self-contained + decoupled from the unmerged looks PR.
SANDBOX_LOOKS_FIXTURE = Path(__file__).resolve().parents[2] / "mart" / "harness" / "fixtures" / "sandbox_looks.json"


def load_looks(*, set_id: str = "eura_mart_looks") -> list[Any]:
    """Load the looks registry (JSON array of Look specs) for the feed's look-coherence axis.
    Returns [] on any failure (empty file on main, missing data) -> standalone-only blend, which
    build_blended_feed handles honestly (#292)."""
    try:
        from services.mart.harness.looks import get_look_set

        return list(get_look_set(set_id))
    except Exception as e:  # empty/missing registry -> honest standalone-only feed
        logger.info("sim live: looks registry unavailable (%s) -> standalone-only feed", e)
        return []


def load_sandbox_looks(path: str | Path | None = None) -> list[Any]:
    """Load the sandbox's committed looks fixture (CD #294 fix c). Empty/missing -> [] (honest
    standalone-only blend). This is the look-coherence input the persistent sandbox exercises."""
    try:
        from services.mart.harness.looks import load_looks_file

        return list(load_looks_file(path or SANDBOX_LOOKS_FIXTURE))
    except Exception as e:
        logger.info("sandbox: looks fixture unavailable (%s) -> standalone-only feed", e)
        return []


def build_capture_deps(user_uuid: str) -> dict[str, Any]:
    """The real capture seams (LocalSegmenter GPT-4V + FashionCLIP + closet_db), reused verbatim
    from the prod fire-and-forget path so the sim captures through the SAME pipeline."""
    from controller.closet_ingest import _build_ingest_deps

    deps = _build_ingest_deps(user_uuid)  # segmenter / embed_fn / existing_fetch / insert_fn
    return {
        "segmenter": deps["segmenter"],
        "embed_fn": deps["embed_fn"],
        "existing_fetch": deps["existing_fetch"],
        "insert_fn": deps["insert_fn"],
    }


def build_live_episode(
    persona: Any,
    sourced_images: list[Any],
    *,
    with_judge: bool = True,
    looks: list[Any] | None = None,
    budget_tier: str = "accessible",
) -> Any:
    """Wire a real Episode: eura_mcp lifecycle + real CV capture + build_blended_feed + DB reader.

    The user + coaching-judge completers route through model_router (sim_user_roleplay /
    sim_coaching_judge). `looks` defaults to the loaded registry (empty on main -> standalone-only).
    """
    from eura_mcp import server as mcp_server
    from eura_mcp.profiles import slug_to_uuid
    from services.closet.profile import DbProfileReader
    from services.mart.harness.feed_blend import build_blended_feed
    from services.sim.harness.coaching_grader import _default_completer as judge_completer
    from services.sim.harness.episode import Episode
    from services.sim.harness.user_sim import _default_completer as user_completer

    return Episode(
        persona=persona,
        reset_fn=mcp_server.reset,
        seed_fn=mcp_server.set_profile,
        send_fn=mcp_server.send_message,
        capture_deps=build_capture_deps(slug_to_uuid(persona.slug)),
        sourced_images=sourced_images,
        profile_reader=DbProfileReader(),
        build_feed_fn=build_blended_feed,
        looks=looks if looks is not None else load_looks(),
        feed_kwargs={"budget_tier": budget_tier},
        user_completer=user_completer,
        coaching_completer=judge_completer,
        with_judge=with_judge,
        provisional_capture=True,  # synthetic/first-run vectors — cleared only by real D6 fixtures
        resolve_uuid=slug_to_uuid,
    )


# --------------------------------------------------------------------------- #
# Persistent sandbox — the live wiring (CD #294)                              #
# --------------------------------------------------------------------------- #
class FrozenReplay:
    """Frozen search + taste-judge replay for the sandbox (CD #294 contract: 'wire frozen replay
    from day one so pokes don't cost money'). Two disk-backed stores (search + taste), reused
    across the sandbox's many calls:

      - RECORD (default): wrap the real SerpAPI + taste judge so each DISTINCT call is fetched
        ONCE and cached; `flush()` writes both stores to disk. Repeat drops reuse the cache.
      - REPLAY (`replay=True`): serve only from the loaded fixtures — fully offline, zero cost,
        deterministic (a call not in the fixture returns empty and is tracked as a miss).

    The stores persist between MCP calls because the sandbox holds one FrozenReplay and the server
    calls `flush()` after each drop. `search_fn` / `judge_fn` are the seams handed to the Mart."""

    def __init__(self, store_dir: str | Path, *, replay: bool = False):
        from services.mart.harness.frozen import (
            frozen_judge,
            frozen_search,
            load_fixture,
            recording_judge,
            recording_search,
        )

        self.dir = Path(store_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._search_path = self.dir / "search.json"
        self._taste_path = self.dir / "taste.json"
        self.replay = replay
        self.search_store: dict = load_fixture(self._search_path) if self._search_path.exists() else {}
        self.taste_store: dict = load_fixture(self._taste_path) if self._taste_path.exists() else {}

        if replay:
            # offline: serve only what was recorded (a miss -> empty + tracked, never a live call)
            self.search_fn = frozen_search(self.search_store)
            self.judge_fn = frozen_judge(self.taste_store)
        else:
            from services.mart.harness.engine import default_search_fn
            from services.mart.harness.grader import _default_taste_judge

            self.search_fn = recording_search(default_search_fn(), self.search_store)
            self.judge_fn = recording_judge(_default_taste_judge, self.taste_store)

    def flush(self) -> None:
        """Persist the record stores so the next session's identical queries replay for free.
        No-op in replay mode (the fixtures are read-only there)."""
        if self.replay:
            return
        from services.mart.harness.frozen import save_fixture

        save_fixture(self.search_store, self._search_path)
        save_fixture(self.taste_store, self._taste_path)


def build_live_sandbox(
    *,
    store_dir: str | Path | None = None,
    frozen_dir: str | Path | None = None,
    replay: bool = False,
    looks: list[Any] | None = None,
    budget_tier: str = "accessible",
    with_taste: bool = True,
    grade_looks: bool = True,
    resolve_links: bool = False,  # CD #302: retailer-link resolution (~17 extra SerpAPI lookups/drop)
    use_vision: bool = False,
) -> Any:
    """Wire a real, PERSISTENT `Sandbox`: eura_mcp lifecycle + real CV capture + DB profile reader
    + the on-main blend, with the Mart's search/judge seams routed through `FrozenReplay` so pokes
    are cached (record) or free + deterministic (replay). `looks` defaults to the committed sandbox
    fixture (CD #294 fix c). Founder-run smoke ONLY — imports torch + a DB connection.

    Returns the `Sandbox`; the `FrozenReplay` is stashed on `sandbox._frozen` so the MCP server /
    CLI can `flush()` it after each drop."""
    from eura_mcp import server as mcp_server
    from eura_mcp.profiles import slug_to_uuid
    from services.closet.profile import DbProfileReader
    from services.sim.harness.sandbox import Sandbox
    from services.sim.harness.state_store import DEFAULT_STORE_DIR, DbStateStore, JsonStateStore

    frozen = FrozenReplay(frozen_dir or (Path(DEFAULT_STORE_DIR).parent / "sandbox_frozen"), replay=replay)

    # CD #294 "DB later" is now: persist the sandbox ledger to the DB by DEFAULT so it survives a
    # Railway redeploy (the local fixtures dir is ephemeral there). An explicit `store_dir` still
    # opts into local JSON for a fully-offline run; the sandbox driver is identical either way.
    state_store = JsonStateStore(store_dir) if store_dir is not None else DbStateStore()

    # The real ingest seams (segmenter/embed/fetch/insert) are USER-AGNOSTIC — the closures take
    # uid/item as args and never close over the constructor's user_id — so one deps dict serves
    # every sandbox user; CaptureSession scopes each ingest by passing user_id at call time. Wired
    # as a LAZY FACTORY (not built here) so constructing the sandbox — which every MCP tool does on
    # first use — does NOT pay the ~100s FASHN/FashionCLIP load. Only `show` (or `prewarm`) triggers
    # it; the MCP server background-prewarms it so no tool call blocks on the model load.
    sandbox = Sandbox(
        state_store=state_store,
        reset_fn=mcp_server.reset,
        seed_fn=mcp_server.set_profile,
        send_fn=mcp_server.send_message,
        end_fn=mcp_server.end_session,
        capture_deps={},
        capture_deps_factory=lambda: build_capture_deps(""),
        profile_reader=DbProfileReader(),
        looks=looks if looks is not None else load_sandbox_looks(),
        budget_tier=budget_tier,
        with_taste=with_taste,
        grade_looks=grade_looks,
        resolve_links=resolve_links,
        use_vision=use_vision,
        search_fn=frozen.search_fn,
        judge_fn=frozen.judge_fn,
        resolve_uuid=slug_to_uuid,
    )
    sandbox._frozen = frozen  # type: ignore[attr-defined]  # server/CLI flush after each drop
    return sandbox
