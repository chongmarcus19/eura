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
from typing import Any

logger = logging.getLogger(__name__)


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
