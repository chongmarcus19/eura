"""Record a frozen search fixture for a spec set — run ONCE (hits live SerpAPI),
then every later A/B replays it offline + deterministically.

Records across the configs we A/B so every search call any of them makes is
captured (raw + brand_gate's brand-filtered variants + the filtered config).
with_taste=False: taste is a separate grader call, it issues no search calls.

  cd backend && python -m services.mart.harness.record_fixture [set_id]
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from services.mart.harness import runner  # noqa: E402
from services.mart.harness.engine import default_search_fn  # noqa: E402
from services.mart.harness.frozen import (  # noqa: E402
    frozen_search,
    recording_judge,
    recording_search,
    save_fixture,
)
from services.mart.harness.grader import _default_taste_judge  # noqa: E402

# The arms a fixture recording covers. `brand_gate_filtered_sourced` is the MART FEED's ship
# config (`mart_factory.MART_CONFIG`) and was missing from this tuple until 2026-08-27 — so the
# config production actually runs had never been recordable, and therefore had never been
# A/B-able on a deterministic replay. A missed fixture returns [] rather than raising, so the
# arm scored 0 on every missed call and read as poor coverage rather than a missing recording.
# Pinned by `test_mart_frozen.test_every_engine_config_has_fixture_coverage`.
#
# NOTE ON COST: adding an arm here means the record pass fetches that arm's distinct calls too.
# `brand_gate_filtered_sourced` shares most of its calls with `brand_gate_filtered` (same gate,
# same selection) — the sourced flags are POST-fetch — so the marginal record cost is small.
# An arm that changes the QUERY or the brand list (a dual-call or floor-mode arm) does not share
# keys and must be recorded after it is built; `_call_key` includes `brands`.
_CONFIGS = (
    "raw_serpapi",
    "brand_gate",
    "brand_gate_filtered",
    "brand_gate_budget",
    "brand_gate_filtered_sourced",
    # The shipped mart-feed arm since 2026-09-16 (the sourced config + the source-level budget cap).
    # Recorded here so that arm can be frozen and compared offline, which `test_mart_frozen` enforces.
    "brand_gate_filtered_sourced_capped",
)
_FIXTURE_DIR = Path(__file__).parent / "fixtures"


async def record(set_id: str) -> tuple[Path, Path]:
    # 1) Record SEARCH live, once per distinct call, across the A/B'd configs.
    search_store: dict = {}
    rec_search = recording_search(default_search_fn(), search_store)
    for cfg in _CONFIGS:
        await runner.run_spec_set(set_id, cfg, search_fn=rec_search, with_taste=False)
        print(f"  search recorded through {cfg}: {len(search_store)} distinct calls")
    search_path = save_fixture(search_store, _FIXTURE_DIR / f"{set_id}.json")

    # 2) Record TASTE against the FROZEN search (so recorded prompts == replay prompts).
    taste_store: dict = {}
    rec_judge = recording_judge(_default_taste_judge, taste_store)
    fz_search = frozen_search(search_store, on_miss="raise")
    for cfg in _CONFIGS:
        await runner.run_spec_set(set_id, cfg, search_fn=fz_search, with_taste=True, judge_fn=rec_judge)
        print(f"  taste recorded through {cfg}: {len(taste_store)} distinct prompts")
    taste_path = save_fixture(taste_store, _FIXTURE_DIR / f"{set_id}.taste.json")
    return search_path, taste_path


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else "starter_v1"
    sp, tp = asyncio.run(record(sid))
    print(f"saved search fixture -> {sp}")
    print(f"saved taste fixture  -> {tp}")
