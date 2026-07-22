"""Entry point: run the collectors and write docs/system-model/.

    cd backend && python -m services.sysmodel.generate            # static + driven
    cd backend && python -m services.sysmodel.generate --static-only

`--static-only` exists because the driven pass costs real LLM calls and about a
minute of wall clock. The static half is the part a CI staleness gate would run
(v2, per board #78), and it needs no keys, no database and no network.

When the driven pass is skipped the artifact says so on its face rather than
rendering an empty arc as though nothing had happened.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from services.sysmodel import collect_static, conviction_probe, findings, render, topology

BACKEND = Path(__file__).resolve().parents[2]
OUT_DIR = BACKEND.parent / "docs" / "system-model"

_EMPTY_DRIVEN = {
    "user_id": "(not run)",
    "sessions": [],
    "stages": [],
    "turn_count": 0,
    "skipped": True,
}


def generate(static_only: bool = False, out_dir: Path = OUT_DIR, user_id: str | None = None) -> Path:
    static = collect_static.collect(BACKEND)

    if static_only:
        driven = dict(_EMPTY_DRIVEN)
    else:
        from services.sysmodel import collect_driven

        driven = collect_driven.collect(user_id or collect_driven.USER_PREFIX + "arc")

    resolved = topology.resolve(static, driven, BACKEND)
    resolved["hypotheses"] = topology.check_hypotheses(static, driven)
    payload = render.build_payload(
        static=static,
        driven=driven,
        resolved=resolved,
        findings=findings.all_findings(static, driven),
        conviction=conviction_probe.probe(),
        backend=BACKEND,
    )
    return render.write(payload, out_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the Eura system model.")
    parser.add_argument("--static-only", action="store_true", help="skip the driven arc (no LLM calls, no database)")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--user-id", default=None, help="driven-run user; must start with test_sysmodel_")
    args = parser.parse_args(argv)

    path = generate(static_only=args.static_only, out_dir=args.out, user_id=args.user_id)
    model = json.loads((args.out / "findings.json").read_text())
    print(
        f"wrote {path}\n"
        f"  derived (static): {len(model['derived_static'])}\n"
        f"  derived (driven): {len(model['derived_driven'])}\n"
        f"  asserted:         {len(model['asserted'])}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
