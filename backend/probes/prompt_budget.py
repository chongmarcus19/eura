"""Prompt budget — what this round's copy actually costs, measured rather than assumed.

CD's review: six items add copy to a prompt with a frozen 13-section cache split, and
nothing was counting. The core prefix is the CACHED half; everything this round adds
lands in the conditional tail, which is the UNCACHED half and is paid on every turn.

    backend/.venv311/bin/python -m probes.prompt_budget            # current
    backend/.venv311/bin/python -m probes.prompt_budget <ref>      # vs a git ref

No model calls. Pure assembly.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.eura_persona import get_system_prompt  # noqa: E402
from prompts.eura_coaching_system import (  # noqa: E402
    _CORE_SECTIONS,
    _PROMPT_SECTIONS,
)


def _live(ctx: dict) -> str:
    """THE PROMPT THE MODEL ACTUALLY GETS.

    An earlier version of this probe measured `build_coaching_prompt`, which is the
    INNER half: the live coaching path goes through `eura_persona.get_system_prompt`,
    which wraps it and appends the four rendered tails — phrase suppression,
    default-outfit diversity, taste activation, and the conditional 5C beats. That is a
    ~11k-character difference, and every one of those tails is in the UNCACHED half.

    Measuring the half that does not include the tails is how a budget report
    understates the per-turn cost of exactly the copy most likely to be added, since a
    ban that has to hold belongs in the tail.
    """
    return get_system_prompt("fashion_question", modality=ctx.get("modality", "voice"), coaching_context=ctx)


#: Contexts that arm different conditional sets. The floor one is what this round grew.
CONTEXTS = {
    "plain": {"current_state": "idle", "modality": "voice"},
    "floor": {"occasion": "a funeral service on saturday", "current_state": "idle", "modality": "voice"},
    "closed": {"occasion": "drinks tonight", "user_closed": True, "current_state": "idle", "modality": "voice"},
}


def measure() -> dict:
    sizes = {name: len(body) for name, body in _PROMPT_SECTIONS.items()}
    core = sum(sizes[n] for n in _CORE_SECTIONS if n in sizes)
    return {
        "sections": sizes,
        "core_chars": core,
        "core_section_count": len(_CORE_SECTIONS),
        "assembled": {name: len(_live(ctx)) for name, ctx in CONTEXTS.items()},
    }


def main(argv: list[str]) -> int:
    now = measure()
    if len(argv) < 2:
        print(json.dumps(now, indent=2, sort_keys=True))
        return 0

    ref = argv[1]
    # Read the OTHER revision's numbers by running this same probe inside a worktree of
    # it — rather than importing two copies of a module that caches at import time.
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json,sys;sys.path.insert(0,'.');from probes.prompt_budget import measure;print(json.dumps(measure()))",
        ],
        capture_output=True,
        text=True,
        cwd=argv[2] if len(argv) > 2 else ".",
    )
    if out.returncode != 0:
        print(f"could not measure {ref}: {out.stderr[-400:]}", file=sys.stderr)
        return 1
    before = json.loads(out.stdout.strip().splitlines()[-1])

    print(f"{'section':38} {'before':>8} {'after':>8} {'delta':>8}")
    for name in sorted(set(before["sections"]) | set(now["sections"])):
        b = before["sections"].get(name, 0)
        a = now["sections"].get(name, 0)
        if b != a:
            print(f"{name:38} {b:8} {a:8} {a - b:+8}")
    print()
    print(
        f"{'CORE (cached prefix)':38} {before['core_chars']:8} {now['core_chars']:8} {now['core_chars'] - before['core_chars']:+8}"
    )
    for ctx in CONTEXTS:
        b = before["assembled"].get(ctx, 0)
        a = now["assembled"].get(ctx, 0)
        print(f"{'assembled: ' + ctx:38} {b:8} {a:8} {a - b:+8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
