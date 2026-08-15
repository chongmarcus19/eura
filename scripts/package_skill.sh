#!/usr/bin/env bash
#
# Package a skill directory into a zip that claude.ai will accept.
#
# The repo copy under Mira/skills/ is the source of truth; the skill that actually
# runs is a claude.ai user skill. This script is the bridge between the two, so the
# exclude rules stop being re-derived by hand on every update.
#
# THIS SCRIPT HAS A PYTHON TWIN: scripts/package_skill.py. Same arguments, same
# output, same exclude rules — it exists because Windows has no `zip` binary and
# Python's zipfile is always there. KEEP THE TWO IN BEHAVIOURAL SYNC: if you change
# the exclude list, the output naming, or the CLI here, change it there in the same
# commit. Same convention as references/personas.md and the PERSONAS dict in
# select_photos.py — two copies of one truth, aligned by hand, with the obligation
# written where whoever edits either one will see it.
#
# Usage:
#   scripts/package_skill.sh Mira/skills/eura-pipeline-audit
#   bash scripts/package_skill.sh ../skills/eura-pipeline-audit
#
# Output:
#   Mira/build/<skill-name>-<YYYY-MM-DD>.zip
#
# The archive contains ONE top-level folder named after the skill, with SKILL.md at
# the top of it — the layout claude.ai expects:
#
#   eura-pipeline-audit/
#     SKILL.md
#     references/*.md
#     scripts/*.py
#
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: package_skill.sh <skill-directory>

Zips a skill directory for upload to claude.ai (Customize -> Skills -> Upload).

Arguments:
  <skill-directory>   Path to the skill (must contain SKILL.md at its root).

Output:
  Mira/build/<skill-name>-<YYYY-MM-DD>.zip  (created, overwritten if it exists)

Excluded from the archive:
  README.md at the skill root   provenance for us, not part of the skill
  __pycache__/  .pytest_cache/  .git/  *.pyc  .DS_Store
EOF
}

die() {
    printf 'package_skill: %s\n' "$1" >&2
    exit "${2:-1}"
}

# Resolve the repo from THIS script's location, not the caller's cwd, so the output
# always lands in Mira/build/ no matter where it is invoked from.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"
BUILD_DIR="$REPO_DIR/build"

case "${1:-}" in
    -h|--help) usage; exit 0 ;;
esac

[ "$#" -eq 1 ] || { usage >&2; exit 2; }

SKILL_ARG="${1%/}"
[ -n "$SKILL_ARG" ] || die "empty skill directory argument" 2
[ -d "$SKILL_ARG" ] || die "no such directory: $SKILL_ARG"

SKILL_DIR="$(cd "$SKILL_ARG" && pwd)"
SKILL_NAME="$(basename "$SKILL_DIR")"
PARENT_DIR="$(dirname "$SKILL_DIR")"

[ -f "$SKILL_DIR/SKILL.md" ] || die "not a skill: $SKILL_ARG has no SKILL.md at its root"

command -v zip >/dev/null 2>&1 || die "zip is not installed (macOS ships it; on Debian/Ubuntu: apt-get install zip)"

mkdir -p "$BUILD_DIR"
OUT="$BUILD_DIR/${SKILL_NAME}-$(date +%Y-%m-%d).zip"

# Remove first rather than letting zip write into an existing archive: zip UPDATES
# in place, so a file deleted from the skill since this morning's run would survive
# in today's zip and get uploaded anyway.
rm -f "$OUT"

# Zip from the skill's parent so the stored paths are <skill-name>/... rather than
# absolute or flattened. Exclude patterns are matched against those stored paths,
# and zip's * crosses / — which is why the root README is excluded by exact path
# while the cache/junk patterns are written to match at any depth.
(
    cd "$PARENT_DIR"
    zip -r -q "$OUT" "$SKILL_NAME" \
        -x "$SKILL_NAME/README.md" \
        -x "*/__pycache__/*" \
        -x "*/.pytest_cache/*" \
        -x "*/.git/*" \
        -x "*/.git" \
        -x "*.pyc" \
        -x "*/.DS_Store"
) || die "zip failed while packaging $SKILL_NAME"

[ -f "$OUT" ] || die "zip reported success but produced no archive at $OUT"

SIZE="$(wc -c < "$OUT" | tr -d '[:space:]')"
COUNT="$(zip -sf "$OUT" | grep -c '^  ' || true)"

printf '%s\n' "$OUT"
printf '%s bytes · %s files\n' "$SIZE" "$COUNT"
