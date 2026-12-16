"""No local in the coaching path may be read before it is bound.

WHY THIS EXISTS, and it is the most useful test in this branch.

`process_user_request` is ~1,000 lines inside a single `try/except Exception`. A local
referenced above its assignment raises `UnboundLocalError`, the broad handler swallows it,
and the turn ships `format_error_response("unknown")` — "Something unexpected happened."
The generated response is discarded and the user gets a canned string.

THAT SHIPPED. The calibration round's C1 check read `_m`, which is bound 223 lines BELOW
it. Every currency question — "what's X wearing these days", "how much is that jacket" —
returned the canned string instead of an answer.

IT PASSED 8,839 UNIT TESTS AND THREE LIVE HARNESS SWEEPS:

  - the unit suite never calls `process_user_request`, so nothing executed the line;
  - the harness scored the runs PASS because `_INFRA_FALLBACKS` did not contain
    "something unexpected happened", so a broken turn read as a clean generated reply.

Two independent instruments, both green, on a turn that was entirely broken. A dynamic
test would only catch the ONE path it exercises; this is static and catches the class, on
every branch, including the ones no fixture reaches.

Guarding the whole module rather than one method: the same shape is available in any long
function, and the check costs milliseconds.
"""

import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

_CONTROLLER = Path(__file__).parent.parent / "controller" / "eura_controller.py"


def _functions():
    tree = ast.parse(_CONTROLLER.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _use_before_bind(fn) -> list[tuple[str, int, int]]:
    """`(name, first_load_line, first_store_line)` for locals read before assignment.

    Comprehension and lambda bodies are their own scope in Python 3, so their targets are
    skipped — counting them produces false positives, which on a guard like this is worse
    than a miss because it teaches people to disable it.
    """
    inner = {
        id(n)
        for parent in ast.walk(fn)
        if isinstance(parent, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda))
        for n in ast.walk(parent)
    }
    args = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
    for extra in (fn.args.vararg, fn.args.kwarg):
        if extra:
            args.add(extra.arg)

    stores, loads, globals_ = {}, {}, set()
    for node in ast.walk(fn):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            globals_.update(node.names)
        if not isinstance(node, ast.Name) or id(node) in inner:
            continue
        bucket = stores if isinstance(node.ctx, ast.Store) else loads
        bucket.setdefault(node.id, []).append(node.lineno)

    out = []
    for name, load_lines in loads.items():
        if name in args or name in globals_ or name not in stores:
            continue  # a parameter, a declared global, or not a local at all
        if min(load_lines) < min(stores[name]):
            out.append((name, min(load_lines), min(stores[name])))
    return out


class TestNoUseBeforeBind:
    @pytest.mark.parametrize("fn", list(_functions()), ids=lambda f: f.name)
    def test_every_local_is_bound_before_it_is_read(self, fn):
        offenders = _use_before_bind(fn)
        assert not offenders, (
            f"{fn.name}: local(s) read before assignment — "
            + ", ".join(f"{n!r} read at line {ld}, bound at line {st}" for n, ld, st in offenders)
            + ". Inside this module's broad try/except this does not crash: it discards the "
            "turn and ships a canned error string."
        )

    def test_the_guard_catches_the_shape_it_was_written_for(self):
        """FALSIFICATION. A guard nobody has seen fail is a guard nobody should trust —
        this is the exact bug that shipped, reduced."""
        src = "def f(hit):\n    if hit and not (_m or {}).get('x'):\n        pass\n    _m = {}\n"
        fn = ast.parse(src).body[0]
        assert [n for n, _, _ in _use_before_bind(fn)] == ["_m"]

    def test_the_guard_does_not_fire_on_a_comprehension_target(self):
        """The false positive that would get this test deleted."""
        src = "def f(rows):\n    out = [c for c in rows if c]\n    return out\n"
        fn = ast.parse(src).body[0]
        assert _use_before_bind(fn) == []

    def test_the_guard_does_not_fire_on_a_reassigned_local(self):
        src = "def f():\n    x = 1\n    x = x + 1\n    return x\n"
        fn = ast.parse(src).body[0]
        assert _use_before_bind(fn) == []
