"""`.env` must not clobber the real environment.

`methods.rating._load_env` hand-rolls a dotenv parser and runs at import. `methods.rating` is
pulled in by `controller.mira_controller` -> `handlers.rating_handlers`, so whatever it does
happens to every process that touches the controller.

It used to assign `os.environ[key] = value` unconditionally, which meant no variable could be
overridden from the environment once the controller was in the process. The coaching harness
found it the expensive way: a run pointed at a LOCAL Postgres spawned its MCP child with the
PROD `DATABASE_URL` out of `.env`, where the MCP's prod-write guard correctly refused. The guard
was right; the environment reaching it was wrong.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import os

from methods.rating import _load_env


def _first_key_in_dotenv() -> str | None:
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.exists():
        return None
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            return line.split("=", 1)[0]
    return None


def test_load_env_does_not_overwrite_an_exported_variable(monkeypatch):
    key = _first_key_in_dotenv()
    if key is None:
        import pytest

        pytest.skip("no .env in this checkout — nothing for the loader to read")
    monkeypatch.setenv(key, "SET-BY-THE-CALLER")
    _load_env()
    assert os.environ[key] == "SET-BY-THE-CALLER", (
        f"_load_env overwrote {key} from .env; a caller's exported value must win"
    )


def test_load_env_still_supplies_what_the_environment_omits(monkeypatch):
    key = _first_key_in_dotenv()
    if key is None:
        import pytest

        pytest.skip("no .env in this checkout — nothing for the loader to read")
    monkeypatch.delenv(key, raising=False)
    _load_env()
    assert os.environ.get(key), f"_load_env stopped supplying {key} when the environment had none"
