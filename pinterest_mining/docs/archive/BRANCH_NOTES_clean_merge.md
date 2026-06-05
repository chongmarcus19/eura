# `pinterest-mining-clean` — branch notes & merge-readiness

**Status:** ready to merge to `main`, **NOT yet merged**. Branched off `origin/main`
(no rebase, no merge run). Created while pausing active mining to refine coaching.

## What this branch is
A clean, backend-compatible snapshot of the pinterest-mining work, rebuilt off
current `main` so it has **zero backend diff** — the only change vs `main` is under
`pinterest_mining/`. That means **no conflict surface** with Marcus's coaching work
and a trivial eventual merge.

```
$ git diff --name-only origin/main | sed 's#/.*##' | sort -u
pinterest_mining
$ git diff --stat origin/main -- backend/
(empty — backend untouched)
```

## Commits
1. **feat(pinterest_mining): exemplar/contrast mining pipeline; retire shelved stage_b machinery**
   - Adds the AVM (authored-vs-mined) + leather-jacket contrast configs/runs and the
     `compile_ways` extractor.
   - Removes the shelved per-slot-marginal machinery (`stage_b*.py`,
     `candidate_rules.jsonl`, `item_consensus.jsonl`, old per-persona configs/runs)
     that the current design supersedes.
2. **docs(pinterest_mining): validation findings + archive prior specs**
   - Divergence-map, consensus-validation verdict, aesthetic-cluster derisk,
     contrast-run findings, on-body/flatlay reference images. Superseded rule-mining
     specs moved to `docs/archive/`.
3. **docs(pinterest_mining): branch notes** (this file).

## What was deliberately EXCLUDED (and where it lives)
These were on the original work-in-progress branch but are **not needed** for a clean
mining merge, so they were left off:

- **`eura_mcp` consensus A/B rig** (`consensus_injection.py`, the `set_consensus`
  tool wiring in `server.py`, `CONSENSUS_AB_HOWTO.md`) — test-only tooling for the
  *paused* mined-grounding experiment; it also monkeypatches the coaching prompt and
  was based on a stale `server.py` that pre-dated ~70 of Marcus's diagnostics commits.
  Keeping it off-branch is what gives us the zero-backend-diff.
- **Throwaway probe harnesses** (`backend/tests/_p0_move_injection.py`,
  `_correctness_lj.py`, `_injection_format_lj.py`, `_author_cold.py`, `_author_cold.json`).
- **Incidental local artifacts** unrelated to mining (`backend/data/semantics/*.json`,
  `color_pallette/config.json`, `frontend/modules/**/expo-module.config.json`,
  `knowledge-mining/output/current/by_source.json`, `backend/tests/fixtures/intent_test_cases.json`).

**All of the above is preserved on the archive branch
`knowledge-mining-pipeline` (commit `9ed154f`, pushed to origin)** — nothing is lost.

## How it was built (the steps)
1. Parked the messy WIP on `knowledge-mining-pipeline` as one commit (`9ed154f`) and
   pushed it — full backup/archive.
2. `git checkout -b pinterest-mining-clean origin/main` — fresh base with all current
   coaching fixes.
3. Replaced `pinterest_mining/` with the archived branch's version
   (`git rm -r pinterest_mining` + `git checkout knowledge-mining-pipeline -- pinterest_mining`),
   then committed it as pipeline + docs.
4. Did **not** carry any backend changes or local-artifact noise.

## To merge later (when ready — do NOT do this until you decide)
```
git checkout main && git pull
git merge pinterest-mining-clean      # fast-forward / clean — no backend conflicts
```
