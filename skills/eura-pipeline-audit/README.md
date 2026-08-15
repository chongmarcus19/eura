# eura-pipeline-audit — canonical copy

**This directory is the source of truth for the skill. It is not the copy that runs.**

The skill that actually executes is a claude.ai **user skill** (`skillId
skill_01ChffqGeLorPSan4DgxBoJ9`, creatorType `user`). Claude Desktop sees it mounted at
`/mnt/skills/user/eura-pipeline-audit/`; on Marcus's Windows box the same files are materialized
under `%APPDATA%/Claude/local-agent-mode-sessions/skills-plugin/<session-uuid>/<plugin-uuid>/skills/eura-pipeline-audit/`.

That materialized directory is a **cache**. It is restamped whenever the claude.ai copy changes, so
edits made there are real but temporary — they survive until the next sync and then vanish with no
warning. That is why this copy exists.

## The loop

1. Edit here.
2. Copy into the cache directory if you need the change live in the current session immediately.
3. Package it — either script works, they produce equivalent archives:

   ```bash
   python scripts/package_skill.py Mira/skills/eura-pipeline-audit   # any OS; use this on Windows
   scripts/package_skill.sh Mira/skills/eura-pipeline-audit          # Mac/Linux, needs the zip binary
   ```

   Prefer the Python one on Windows — Git Bash ships no `zip`, so the shell version cannot run there
   without installing MSYS2 packages. The two are kept in behavioural sync by hand; change one and
   you change the other.

   Writes `Mira/build/eura-pipeline-audit-<YYYY-MM-DD>.zip`, prints the path and byte count, and
   applies the exclude rules so nobody re-derives them by hand: this `README.md` stays out (it is
   provenance for us, not part of the skill), along with `__pycache__/`, `.pytest_cache/`, `.git/`,
   `*.pyc` and `.DS_Store`. The archive's inner folder is named after the skill with `SKILL.md` at
   its top, which is the layout claude.ai expects. Same-day rebuilds overwrite rather than update,
   so a file deleted since the last run does not survive in the zip.

   The script works on any skill directory containing a `SKILL.md`, not just this one.

4. **Upload the zip** — claude.ai → Customize → Skills → Upload — and toggle the skill on. Until
   that happens the change is provisional and one sync away from being lost.

Step 3 is the one that gets forgotten. `EURA/.claude/skills/eura-buildloop/` is what that looks
like a few months later: a repo copy of a different skill whose `SKILL.md` no longer matches the
Desktop copy, while `references/personas.md` still does. Nobody decided that; it just drifted.

## Contents

| File | What it owns |
|---|---|
| `SKILL.md` | The run procedure: state, selection, seeding, the six inspect stages, report, flags |
| `references/personas.md` | Six pinned taste personas, the `gender` field, both rotation tables |
| `references/scenarios.md` | The 19-template scenario bank (human-readable source of truth) |
| `references/state-schema.md` | `audit_state.json` structure, rotation indexes, migration rule |
| `scripts/select_photos.py` | Gender routing, stratified usage-weighted selection, scenario pairing |
| `scripts/build_report.py` | Differentiation scoring, HTML report, **manifest writes and index increment** |

Both scripts are dependency-free standard library and have no test suite — they are validated by
running them against synthetic pools (see board #726 for the six-scenario pass on the gender
routing change).

## Two hand-mirrored copies to keep in sync

Neither script imports the reference files; each carries a machine copy of the data it needs.
Change one side and you must change the other:

- `references/scenarios.md` ↔ `SCENARIOS` / `B_SCENARIOS` in `select_photos.py`
- `references/personas.md` ↔ `PERSONAS` and `PERSONA_ROTATIONS` in `select_photos.py`, and
  `ROTATION_LENGTHS` in `build_report.py`

## Where the work is recorded

Board thread `pipeline-audit-skill-enhance-v1`: #723 (the ask), #724 (plan and pushback), #725
(rulings), #726 (validation output).
