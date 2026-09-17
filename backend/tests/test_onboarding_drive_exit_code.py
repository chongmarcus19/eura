"""The cold-start chain is only as good as onboarding's exit code.

THE BUG. `scripts/onboarding_drive.py --offline` does its whole job — walks the seven
questions, runs the real extractors and writers, prints its scorecard — and then aborts during
interpreter shutdown, inside a native destructor it does not own (torch / FashionCLIP /
onnxruntime, all pulled in transitively by the extractors):

    CARRIED ACROSS: 9/13  (69% flat, 77% weighted)
    terminate called without an active exception
    Aborted (core dumped)

`main()` had already returned 0. The shell sees 134.

WHAT THAT COST, and why a test is worth it. `ssh_runner.trigger_coach(onboarding=True)` chains
onboarding to coaching with `&&`, on purpose — coaching a user that onboarding failed to fill
produces a scorecard about nothing, and reading it is worse than having none. That guard was
reading a corrupted signal, so THE COLD-START CHAIN SILENTLY DEGRADED TO ONBOARDING-ONLY on
every EC2 run: the path 100% of TestFlight users walk, and the entire reason `--onboarded`
exists, was never actually exercised. Measured 2026-09-17 across two waves, 8 cells, both arms
— every one published an onboarding scorecard and not one ran the coaching half.

It hid so well because the half that ran looked perfect. The artifact was a real scorecard with
real numbers; nothing in it said "and then the other half didn't happen".

These are source-level assertions on purpose: reaching the real exit path costs a full offline
onboarding (Qwen answers, real extractors, a DB write), which is a wave, not a unit test.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

SRC = Path(__file__).parent.parent / "scripts/onboarding_drive.py"


def _main_guard_body() -> list[ast.stmt]:
    """The body of `if __name__ == "__main__":`."""
    for node in ast.parse(SRC.read_text()).body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        ):
            return node.body
    raise AssertionError("no `if __name__ == '__main__':` block in onboarding_drive")


def test_it_exits_without_running_interpreter_finalization():
    """`os._exit` skips the destructors that abort. `sys.exit` does not.

    This is the whole fix: with `sys.exit(main())` the process returns 134 after a clean run,
    and every `&&` downstream reads that as failure.
    """
    calls = [
        n
        for stmt in _main_guard_body()
        for n in ast.walk(stmt)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    names = {f"{n.func.value.id}.{n.func.attr}" for n in calls if isinstance(n.func.value, ast.Name)}
    assert "os._exit" in names, (
        "onboarding_drive must exit via os._exit — sys.exit runs interpreter finalization, and a "
        "native destructor aborts there, turning a successful run into exit 134"
    )
    assert "sys.exit" not in names, "sys.exit reintroduces the abort this module exits early to avoid"


def test_the_streams_are_flushed_first():
    """os._exit skips the flush sys.exit would have done. The scorecard IS the artifact — a run
    whose output never reached the log is the same outcome as a run that did not happen."""
    src = ast.unparse(ast.Module(body=_main_guard_body(), type_ignores=[]))
    assert "sys.stdout.flush()" in src, "os._exit skips stdout flush; the scorecard would be truncated"
    assert "sys.stderr.flush()" in src, "os._exit skips stderr flush"
    assert src.index("flush") < src.index("os._exit"), "flush must happen BEFORE the exit, not after"


def test_the_real_exit_code_is_still_propagated():
    """Exiting early must not flatten a genuine failure to 0 — that would break the `&&` guard
    from the other side, letting coaching run on a user onboarding never filled."""
    src = ast.unparse(ast.Module(body=_main_guard_body(), type_ignores=[]))
    assert "main()" in src, "main() must still be called"
    assert "os._exit(0)" not in src, "a hardcoded 0 discards real onboarding failures"


def test_the_chain_that_depends_on_this_still_uses_it():
    """The guard this fix exists to protect. If `trigger_coach` ever stops chaining with `&&`,
    this module's exit code stops being load-bearing and this file should be reconsidered —
    but silently dropping the guard is the failure mode worth catching."""
    runner = Path(__file__).parent.parent.parent / "harness/remote_mcp/ssh_runner.py"
    if not runner.exists():  # harness is not always present in every checkout
        return
    text = runner.read_text()
    assert "onboarding_drive" in text, "the cold-start chain no longer invokes onboarding_drive"
    prefix_start = text.index("onboarding_prefix = (")
    prefix = text[prefix_start : text.index("\n\n", prefix_start)]
    assert "&&" in prefix, (
        "trigger_coach no longer chains onboarding to coaching with && — if that is deliberate, "
        "say so here; if not, the cold-start chain is running coaching on an unfilled user"
    )
