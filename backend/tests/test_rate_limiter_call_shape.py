"""Every rate limiter must unpack its tuple — the guard for a limiter that limited everyone.

WHAT HAPPENED. `RateLimiter.is_rate_limited` returns `(is_limited, remaining,
reset_time)`. A populated tuple is ALWAYS truthy, so

    if rate_limiter.is_rate_limited(key, limit, window):   # WRONG
        raise HTTPException(429, ...)

refuses every caller on their first request. Two routes shipped with that shape
in PR #729 — the cost-and-abuse batch — and both were inert in the direction
nobody checks: a limiter that over-limits looks like a working limiter until
someone tries to use the endpoint.

  - `POST /style/signals` returned 429 to every upload.
  - `GET /mart/feed?retry=true` refused every retry, so the failure latch the
    limiter was added to protect could never be cleared by the human override it
    exists for.

WHY A SOURCE SCAN AND NOT A BEHAVIOUR TEST. A behaviour test needs the route's
whole world stood up, so each new limiter needs a new test and the ones nobody
writes are exactly the ones that carry the bug. The mistake has a SHAPE, and the
shape is greppable: a bare call to `is_rate_limited` in a boolean position. This
catches the next one for free, including in routes that do not exist yet.

Run:  cd backend && pytest tests/test_rate_limiter_call_shape.py -q
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

BACKEND = Path(__file__).parent.parent
_SCANNED = ("api", "controller", "services")


def _is_limiter_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("is_rate_limited", "_mem_check", "_db_check")
    )


def _offences_in(path: Path) -> list[str]:
    """Limiter calls used directly as a truth value, rather than unpacked."""
    tree = ast.parse(path.read_text(), filename=str(path))
    bad: list[str] = []
    for node in ast.walk(tree):
        # `if <call>:` / `while <call>:` — the whole tuple as a condition.
        tests = []
        if isinstance(node, (ast.If, ast.While, ast.IfExp)):
            tests.append(node.test)
        elif isinstance(node, ast.BoolOp):
            tests.extend(node.values)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            tests.append(node.operand)

        for t in tests:
            if _is_limiter_call(t):
                try:
                    where = path.relative_to(BACKEND)
                except ValueError:  # the self-test's tmp_path lives outside the tree
                    where = path.name
                bad.append(f"{where}:{t.lineno}")
    return bad


def test_no_limiter_result_is_used_as_a_bare_truth_value():
    offences: list[str] = []
    for root in _SCANNED:
        for path in sorted((BACKEND / root).rglob("*.py")):
            offences.extend(_offences_in(path))

    assert not offences, (
        "A rate limiter result is being used as a truth value. is_rate_limited returns "
        "(is_limited, remaining, reset_time) and a populated tuple is always truthy, so this "
        "refuses EVERY caller on their first request. Unpack it:\n"
        "    is_limited, _, _ = rate_limiter.is_rate_limited(...)\n"
        "    if is_limited:\n"
        "Offending sites:\n  " + "\n  ".join(offences)
    )


def test_the_guard_actually_catches_the_shape(tmp_path):
    """A guard that cannot fail is not a guard."""
    bad = tmp_path / "bad_route.py"
    bad.write_text("def f(u):\n    if rate_limiter.is_rate_limited(u, 1, 60):\n        return 429\n")
    assert _offences_in(bad), "the scanner missed the exact shape it exists to catch"

    good = tmp_path / "good_route.py"
    good.write_text(
        "def f(u):\n    is_limited, _, _ = rate_limiter.is_rate_limited(u, 1, 60)\n"
        "    if is_limited:\n        return 429\n"
    )
    assert not _offences_in(good), "the scanner flagged a correctly unpacked call"
