"""Entry point: run the collectors and write docs/system-model/.

    cd backend && python -m services.sysmodel.generate            # static + driven
    cd backend && python -m services.sysmodel.generate --static-only
    cd backend && python -m services.sysmodel.generate --check    # CI staleness gate

`--static-only` exists because the driven pass costs real LLM calls and about a
minute of wall clock. The static half needs no keys, no database and no network.

When the driven pass is skipped the artifact says so on its face rather than
rendering an empty arc as though nothing had happened.

`--check` is the anti-rot gate (board #78 Q2, sequenced as v2 so the generator
was trusted before a job failed builds on it). It regenerates the STATIC facts
into a temp directory and compares them with what is committed, exiting non-zero
on any difference. Only the static half is compared: the driven capture depends
on live LLM output and would differ between two honest runs, so gating on it
would produce a flaky build rather than a true one.

This is the mechanism that makes the model canonical rather than aspirational.
Without it the artifact rots exactly like the documents it replaced — the only
difference being that it would rot while looking authoritative.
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


def committed_driven(out_dir: Path = OUT_DIR) -> dict | None:
    """The driven capture already committed beside the page, if there is one.

    WHY THIS EXISTS — A LANDMINE IN A DOCUMENTED PROCEDURE.
    `--static-only` used to substitute an EMPTY driven payload, so running the
    command every kickoff prompt tells you to run silently deleted the driven half
    of the artifact: 3 findings to 0, cost and drop reasons gone. And `--check`
    could not catch it, BY CONSTRUCTION — it deliberately compares only the static
    half, because gating on live LLM output would be flaky. So the one guard we
    have was blind to it and the change would have shipped green. Reported from a
    real build (eura-board #105) after it happened.

    A static-only run says "I did not measure the driven half", which is not the
    same as "the driven half is empty" — the model insists on that distinction
    everywhere else, and got it wrong about itself.

    Falls back to the copy embedded in index.html so an artifact generated before
    driven.json existed still round-trips.
    """
    sidecar = out_dir / "driven.json"
    if sidecar.exists():
        try:
            return json.loads(sidecar.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass

    page = out_dir / "index.html"
    if page.exists():
        text = page.read_text(encoding="utf-8", errors="replace")
        marker = '<script id="model" type="application/json">'
        start = text.find(marker)
        if start != -1:
            end = text.find("</script>", start)
            if end != -1:
                try:
                    return json.loads(text[start + len(marker) : end]).get("driven")
                except json.JSONDecodeError:
                    pass
    return None


def generate(
    static_only: bool = False,
    out_dir: Path = OUT_DIR,
    user_id: str | None = None,
    drop_driven: bool = False,
) -> Path:
    static = collect_static.collect(BACKEND)

    if static_only:
        # PRESERVE what was captured, rather than blanking it. Dropping the arc
        # has to be asked for explicitly.
        carried = None if drop_driven else committed_driven(out_dir)
        driven = carried if carried else dict(_EMPTY_DRIVEN)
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


def check(committed_dir: Path = OUT_DIR) -> tuple[bool, str]:
    """Is the committed model still true of the code? Returns (ok, report).

    Compares the STATIC facts only. `derived_driven` comes from live LLM output
    and legitimately differs between two honest runs, so gating on it would make
    the build flaky and teach people to ignore it — the fastest way to kill a
    guard is to have it cry wolf.
    """
    import tempfile

    if not (committed_dir / "static.json").exists():
        return False, f"no committed model at {committed_dir} — run the generator and commit it"

    with tempfile.TemporaryDirectory() as tmp:
        generate(static_only=True, out_dir=Path(tmp))
        fresh_static = json.loads((Path(tmp) / "static.json").read_text())
        fresh_findings = json.loads((Path(tmp) / "findings.json").read_text())

    old_static = json.loads((committed_dir / "static.json").read_text())
    old_findings = json.loads((committed_dir / "findings.json").read_text())

    problems: list[str] = []

    # Schema and column verdicts — the derived truth.
    for table in sorted(set(fresh_static["schema"]) ^ set(old_static["schema"])):
        side = "added to" if table in fresh_static["schema"] else "gone from"
        problems.append(f"  table {table!r} {side} the code but not the committed model")

    fresh_cols, old_cols = fresh_static["columns"], old_static["columns"]
    for key in sorted(set(fresh_cols) ^ set(old_cols)):
        side = "new in code" if key in fresh_cols else "removed from code"
        problems.append(f"  column {key} {side}, committed model disagrees")
    for key in sorted(set(fresh_cols) & set(old_cols)):
        new, old = fresh_cols[key]["verdict"], old_cols[key]["verdict"]
        if new != old:
            problems.append(f"  column {key}: committed says {old!r}, code says {new!r}")

    # Derived-static findings, compared by title.
    fresh_titles = {f["title"] for f in fresh_findings["derived_static"]}
    old_titles = {f["title"] for f in old_findings["derived_static"]}
    for title in sorted(old_titles - fresh_titles):
        problems.append(f"  finding no longer true, still committed: {title}")
    for title in sorted(fresh_titles - old_titles):
        problems.append(f"  finding true of the code, missing from the model: {title}")

    if not problems:
        return True, "system model is current with the code"

    head = (
        f"The committed system model is STALE — {len(problems)} difference(s).\n"
        "The artifact is generated, so do not edit docs/system-model/ by hand. Run:\n"
        "    cd backend && python -m services.sysmodel.generate --static-only\n"
        "and commit the result (or run without --static-only to refresh the driven arc too).\n"
    )
    return False, head + "\n".join(problems[:40]) + (
        f"\n  ... and {len(problems) - 40} more" if len(problems) > 40 else ""
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the Eura system model.")
    parser.add_argument("--static-only", action="store_true", help="skip the driven arc (no LLM calls, no database)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail if the committed model no longer matches the code (CI gate; writes nothing)",
    )
    parser.add_argument(
        "--drop-driven",
        action="store_true",
        help="with --static-only, DISCARD the committed driven arc instead of carrying it forward",
    )
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--user-id", default=None, help="driven-run user; must start with test_sysmodel_")
    args = parser.parse_args(argv)

    if args.check:
        ok, report = check(args.out)
        print(report)
        return 0 if ok else 1

    path = generate(
        static_only=args.static_only,
        out_dir=args.out,
        user_id=args.user_id,
        drop_driven=args.drop_driven,
    )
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
