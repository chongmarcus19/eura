"""R4 — the shared way to assert that a caller still calls.

FOUR IDIOMS FOR THIS ALREADY EXIST IN THIS DIRECTORY, invented separately, each after a
different silent drop: `inspect.getsource` against a declared field tuple
(`test_coach_loop.py`), source-text pinning of one expression (`test_pool_isolation.py`), a
`subprocess grep` over the backend tree (`test_scenario_coverage.py`), and runtime sabotage
(`test_run_coach_dry_run.py`). They agree on the shape of the problem and disagree on
everything else, so a fifth call site tends to get a fifth idiom, or none.

This is the one to reach for when a wave adds a call site. It is deliberately the weakest of
the four — a token in the callee's source — because that is the check that survives contact
with a refactor. A stronger check that has to be rewritten every time someone renames a local
gets deleted the second time it is wrong, and then the call site has nothing.

WHAT THIS CANNOT DO, said plainly so nobody reads more into a green row than it carries: it
proves the CALL IS WRITTEN, not that it RUNS. `coverage` had a written call for the life of
the field and never ran on a real run. That is what `test_scorer_reachability.py` is for, and
the two are complements: this one fails when someone deletes a caller, that one fails when the
caller is there and the value still does not arrive.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any


def source_of(where: Any) -> str:
    """Source text for a function, method, class, module, or a Path to a file."""
    if isinstance(where, (str, Path)):
        return Path(where).read_text(encoding="utf-8")
    return inspect.getsource(where)


def describe(where: Any) -> str:
    if isinstance(where, (str, Path)):
        return str(where)
    return getattr(where, "__qualname__", None) or getattr(
        where, "__name__", repr(where)
    )


def assert_reachable(where: Any, token: str, *, why: str) -> None:
    """`token` must still appear in `where`'s source.

    `why` is not decoration. It is what the next person reads when this fails, and the failure
    is always "someone removed a line that looked unused." Say what stops arriving.
    """
    src = source_of(where)
    assert token in src, (
        f"{describe(where)} no longer contains {token!r}.\n"
        f"WHAT THIS COSTS: {why}\n"
        f"If the call moved, re-point this row at where it moved to. If it was deleted on "
        f"purpose, delete this row in the same commit and say so in the message — a caller "
        f"removed quietly is the failure family this round is named for."
    )
