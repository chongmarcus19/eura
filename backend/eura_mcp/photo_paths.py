"""Where a pinned photo reference can live on disk. ONE list, TWO callers.

WHY THIS MODULE EXISTS. Two `nonfashion` runs were reported in the Phase F wave as having "died on
turn 1 naming a missing image", and the round report called it a path bug. It is neither a path bug
nor a missing file:

  * both images are tracked, were on the wave branch, and are ancestors of main;
  * `eura_mcp.server._resolve_photo` -- the resolver that would have RUN -- tries the bare ref and
    then the ref relative to `backend/`, and the second branch resolves them;
  * `harness.remote_mcp.server.run_coach`'s PRE-FLIGHT, for a pack with no `photo_folder`, checked
    `Path(fname).is_file()` AND NOTHING ELSE.

So the two runs never reached the box. They were rejected by a guard whose entire purpose is to stop
a run firing with an unresolvable image, using a NARROWER RESOLVER THAN THE ONE THAT WOULD HAVE RUN.
Both were written by the same author in the same round and neither was checked against the other:
failure family 3, and register entry 19.

THE FIX IS ONE FUNCTION, NOT A SECOND COPY OF THE BRANCH. Copying `_BACKEND / ref` into the
pre-flight would fix these two runs and leave the two resolvers free to drift apart again, which is
the thing family 3 is about. A guard that predicts what another function will do has to ask that
function, and this is the smallest thing both can ask.

Pure. No I/O beyond `is_file`, no project imports, never raises.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["BACKEND_ROOT", "local_candidates", "resolve_local"]

#: `backend/`. The repo layout puts pinned diagnostic frames under `backend/data/...` while the
#: harness runs from the REPO ROOT, so a repo-relative pin like `data/diagnostic_nonfashion/x.jpg`
#: is correct in the pack and wrong against the cwd. That mismatch is the whole defect.
BACKEND_ROOT = Path(__file__).resolve().parent.parent


def local_candidates(ref: str) -> list[Path]:
    """Every place a local photo reference may resolve, in the order the resolver tries them.

    Order is BARE-REF FIRST, deliberately and unchanged: every existing caller that passes a real
    absolute or cwd-relative path keeps its exact behaviour and pays no extra stat.
    """
    if not ref:
        return []
    return [Path(ref), BACKEND_ROOT / ref]


def resolve_local(ref: str) -> str | None:
    """The first candidate that is a file, or None. None means "ask Drive", not "broken"."""
    for candidate in local_candidates(ref):
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:  # noqa: PERF203 -- a bad path must not raise out of a resolver
            continue
    return None
