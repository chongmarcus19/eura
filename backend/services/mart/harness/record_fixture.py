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
from services.mart.harness.frozen import recording_search, save_fixture  # noqa: E402

_CONFIGS = ("raw_serpapi", "brand_gate", "brand_gate_filtered")
_FIXTURE_DIR = Path(__file__).parent / "fixtures"


async def record(set_id: str) -> Path:
    store: dict = {}
    rec = recording_search(default_search_fn(), store)
    for cfg in _CONFIGS:
        await runner.run_spec_set(set_id, cfg, search_fn=rec, with_taste=False)
        print(f"  recorded through {cfg}: {len(store)} distinct calls so far")
    return save_fixture(store, _FIXTURE_DIR / f"{set_id}.json")


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else "starter_v1"
    path = asyncio.run(record(sid))
    print(f"saved fixture -> {path}")
