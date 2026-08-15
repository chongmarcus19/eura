#!/usr/bin/env python3
"""Package a skill directory into a zip that claude.ai will accept.

The Python twin of package_skill.sh. Same arguments, same output path, same exclude rules, same
printed summary — pick whichever suits the machine you are on.

WHY BOTH EXIST: the bash version shells out to `zip`, which macOS ships and most Linux boxes have,
and which WINDOWS DOES NOT. Git Bash on Windows has no zip binary, so packaging a skill there meant
installing MSYS2 packages to run one command. Python 3 is already on every machine that touches
this repo — both founders' laptops, CI, and Desktop's sandbox — and zipfile is in the standard
library. This version has no external dependency of any kind.

    macOS / Linux   either works; the bash one is the muscle-memory default
    Windows         use this one

KEEP THE TWO IN BEHAVIOURAL SYNC. If you change the exclude list, the output naming, or the CLI in
one, change the other in the same commit. This is the same convention references/personas.md and the
PERSONAS dict in select_photos.py already run on: two copies of one truth, kept aligned by hand,
with the obligation written down where whoever edits either one will see it.

The archives will not be byte-identical across the two — zip implementations differ on timestamps,
compression level and member ordering — and that is fine. The contract is that EXTRACTING them
produces identical trees.

Usage:
    python scripts/package_skill.py Mira/skills/eura-pipeline-audit

Output:
    Mira/build/<skill-name>-<YYYY-MM-DD>.zip

The archive holds ONE top-level folder named after the skill, with SKILL.md at the top of it:

    eura-pipeline-audit/
      SKILL.md
      references/*.md
      scripts/*.py
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from datetime import date
from pathlib import Path

# Excluded at ANY depth. Cache and OS litter that would otherwise ride along into the upload.
EXCLUDED_DIRS = {"__pycache__", ".pytest_cache", ".git"}
EXCLUDED_NAMES = {".DS_Store"}
EXCLUDED_SUFFIXES = {".pyc"}

# Excluded at the SKILL ROOT ONLY, not recursively: README.md there is provenance for us and is not
# part of the skill, but a references/README.md would be content and should ship.
EXCLUDED_AT_ROOT = {"README.md"}


def die(message: str, code: int = 1) -> None:
    print(f"package_skill: {message}", file=sys.stderr)
    raise SystemExit(code)


def is_excluded(path: Path, skill_dir: Path) -> bool:
    rel = path.relative_to(skill_dir)
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return True
    if path.name in EXCLUDED_NAMES:
        return True
    if path.suffix in EXCLUDED_SUFFIXES:
        return True
    return len(rel.parts) == 1 and rel.parts[0] in EXCLUDED_AT_ROOT


def members(skill_dir: Path) -> list[Path]:
    """Files to archive, sorted so the member order is stable run to run."""
    return sorted(
        p for p in skill_dir.rglob("*") if p.is_file() and not is_excluded(p, skill_dir)
    )


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Zip a skill directory for upload to claude.ai (Customize -> Skills -> Upload).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Excluded from the archive:\n"
            "  README.md at the skill root   provenance for us, not part of the skill\n"
            "  __pycache__/  .pytest_cache/  .git/  *.pyc  .DS_Store\n"
        ),
    )
    ap.add_argument("skill_directory", help="Path to the skill (must contain SKILL.md at its root)")
    args = ap.parse_args()

    # Resolve the repo from THIS file's location rather than the caller's cwd, so the output always
    # lands in Mira/build/ no matter where the command was run from. Matches the bash version.
    repo_dir = Path(__file__).resolve().parent.parent
    build_dir = repo_dir / "build"

    raw = args.skill_directory.rstrip("/\\")
    if not raw:
        die("empty skill directory argument", 2)

    skill_dir = Path(raw)
    if not skill_dir.is_dir():
        die(f"no such directory: {args.skill_directory}")
    skill_dir = skill_dir.resolve()

    if not (skill_dir / "SKILL.md").is_file():
        die(f"not a skill: {args.skill_directory} has no SKILL.md at its root")

    skill_name = skill_dir.name
    build_dir.mkdir(parents=True, exist_ok=True)
    out = build_dir / f"{skill_name}-{date.today().isoformat()}.zip"

    # Remove before writing rather than opening in append mode. zipfile's "a" would ADD to the
    # existing archive, so a file deleted from the skill since this morning's run would survive
    # inside this afternoon's zip and get uploaded anyway. Same reasoning as the bash version's
    # rm -f: "overwrite if a same-day zip exists" is only true if the old one is gone first.
    if out.exists():
        out.unlink()

    files = members(skill_dir)
    if not files:
        die(f"nothing to archive under {args.skill_directory}")

    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, arcname=str(Path(skill_name) / f.relative_to(skill_dir)).replace("\\", "/"))
    except OSError as e:
        die(f"could not write {out}: {e}")

    if not out.is_file():
        die(f"reported success but produced no archive at {out}")

    print(out)
    print(f"{out.stat().st_size} bytes · {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
