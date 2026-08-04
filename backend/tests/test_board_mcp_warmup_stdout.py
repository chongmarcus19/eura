"""The warm-up thread must never touch the process-global sys.stdout.

STDOUT IS THE MCP PROTOCOL CHANNEL. board_mcp is a stdio server: JSON-RPC frames go out on stdout
and nothing else may. The first version of the startup warm-up wrapped its imports in
`contextlib.redirect_stdout(sys.stderr)` — which mutates sys.stdout for the WHOLE PROCESS, not just
the calling thread. While that redirect was held, the main thread's `initialize` reply went to
stderr; the client waited 60s for a response that was sitting in the log file, then dropped the
server. The entire eura-board toolset vanished from Claude Desktop.

The module-level redirect in server.py is fine — it runs single-threaded before serving begins.
This guards the threaded one, which is the only place the race exists.
"""

from __future__ import annotations

import sys
import time


def test_warmup_never_swaps_global_stdout():
    """Poll sys.stdout while the warm-up thread runs. It must be the same object throughout.

    Polling rather than checking once at the end: the redirect is a CONTEXT MANAGER, so it restores
    stdout when it exits. A single check after the thread finishes would pass against the exact bug
    this test exists to catch — the window is only open while the imports are in flight.
    """
    import board_mcp.server  # noqa: F401  — importing starts the warm-up thread

    original = sys.stdout
    deadline = time.time() + 6.0
    while time.time() < deadline:
        assert sys.stdout is original, (
            "the warm-up thread swapped the process-global sys.stdout — MCP protocol frames would "
            "go to stderr and the client drops the server as disconnected"
        )
        time.sleep(0.01)


def test_warmup_runs_off_the_main_thread():
    """The reason it is threaded at all: a slow import inline delays the stdio handshake, and
    Desktop marks a server that does not answer `initialize` promptly as failed to start."""
    import inspect

    import board_mcp.server as srv

    # Comments stripped first: the function documents WHY it must not redirect stdout, and a naive
    # substring check matches that explanation and fails on correct code.
    src = inspect.getsource(srv._warm_pipeline_imports)
    code = " ".join(line.split("#", 1)[0] for line in src.splitlines())
    assert "threading.Thread" in code
    assert "daemon=True" in code, "must not keep the interpreter alive after Desktop closes the pipe"
    assert "redirect_stdout(" not in code, (
        "redirect_stdout mutates the process-global stdout; on a thread it corrupts the MCP channel"
    )
