# Eura system model

`index.html` is the canonical reference for how Eura's subsystems connect. Open it
in any browser — no server, no network, no build step.

## It is generated. Do not hand-edit it.

That is the entire point. The documents in this repo rotted, provably, and in one
week: the camera hook was documented as a stub after it had shipped to device;
weather was described as hardcoded after it was made real; Phase D was listed
"Next" while it was live. A hand-maintained diagram is a document with better
graphics, and it would rot the same way.

So the artifact is an output. If something in it is wrong, fix the collector and
regenerate. A correction typed into the HTML survives exactly until the next run.

## Regenerating

```bash
cd backend

# static only — no LLM calls, no database, no network. This is what a CI
# staleness gate would run.
python -m services.sysmodel.generate --static-only

# full — also replays a scripted arc through the real controller (~1 min,
# costs LLM calls, writes to test_sysmodel_* users only)
python -m services.sysmodel.generate
```

## What produced each claim

The page labels every finding by how it was found, and the three classes are
visually distinct because conflating them is the failure this model exists to end:

| Class | Meaning | Trust it because |
|---|---|---|
| **derived · static** | Found by walking the AST and SQL of the code at the stated commit | It regenerates; no human in the loop |
| **derived · driven** | Observed in a captured run | It happened. But an *absence* here is never evidence an edge is dead — one run shows one path |
| **asserted** | Human judgement about what Eura *should* do | It is dated and owned so it can be argued with. No analyser produces these |

Static analysis reads code that exists. It can find "this pipe goes nowhere"; it
cannot find "this building needs a second staircase."

## Why two collectors

A driven run can never prove a field is never read — and "written but never read"
is the highest-value cell, the one that produced every doc-rot finding. Static
analysis supplies it. Static analysis in turn cannot tell you a gate is never
taken, or that a stage costs four seconds. The value is where they disagree.

The static collector's precision is load-bearing and is pinned by tests
(`backend/tests/test_sysmodel_static.py`). `taste_signals` exists in this codebase
both as a `distilled_sessions` column and as an LLM payload dict key; a collector
that matches on the bare name gets the answer backwards.

## Privacy

The driven collector runs against the **production** database. Two hard guards:

1. Users must be namespaced `test_sysmodel_*`, enforced before anything runs.
2. Captured turns are built by **allowlist**, never scrubbed by denylist. Only
   booleans, numbers and closed enums survive. Responses, prompt excerpts and
   transcripts never enter the capture, so they cannot reach the page even by
   accident — including via a diagnostics key that does not exist yet.

## Asking it questions

The page is for reading. For a specific question there is an MCP server, so a
factual disagreement is a lookup rather than a conversation:

```jsonc
// .mcp.json
"eura-sysmodel": {
  "command": "sh",
  "args": ["-c", "cd <repo>/backend && exec venv/bin/python -m sysmodel_mcp.server"]
}
```

| Tool | Answers |
|---|---|
| `check_column("mart_events.event_type")` | who writes it, who reads it, is it dead |
| `check_table("pinterest_boards")` | column verdicts, and whether a deploy builds it at all |
| `check_function("sync_user_pinterest")` | live / nonprod_only / orphan, with call sites |
| `findings("write-only")` | the findings list, filtered |
| `model_status()` | is the committed model still true of the code? |
| `regenerate(driven=False)` | rebuild it |
| `model_guide()` | what the verdicts mean, and what **not** to conclude |

It reads the committed model off disk on every call, so it never serves a
cached answer, and every response carries how old the model is.

## Files

- `index.html` — the model
- `static.json` — every column with its verdict, writers and readers, so a claim
  can be checked or diffed between commits without re-running anything
- `functions.json` — reachability per function, one row per line
  (`file::name -> verdict|layer|subsystem|line`)
- `findings.json` — the findings, machine-readable
