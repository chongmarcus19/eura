# Stage A — observation extraction

Turns one Pinterest query/board into validated, versioned observations.

```
discover (bridge) -> download (+sha256) -> gate+extract (vision) -> validate -> JSONL
```

## Files
- `extraction_prompt.md` — the vision prompt (gate + extract). The core craft. Edit it → the
  `prompt_version` hash on every record changes automatically.
- `aesthetic_vocab.json` — controlled aesthetic enum (founder owns it).
- `stage_a.py` — orchestrator.
- `config.example.json` — a run definition (query + target_conditions + limits).

## Run it

**With an API key (one shot):**
```bash
export ANTHROPIC_API_KEY=sk-...
python stage_a.py extract --config config.example.json
```

**Without a key (manual / Claude-as-vision, like the gold-set rounds):**
```bash
python stage_a.py discover --config config.example.json   # bridge -> download -> stage to_extract/*.json
# fill each task's "extraction" field by running its "prompt" + image through a vision model
python stage_a.py ingest --config config.example.json     # validate + write JSONL
```

Prereqs: the Kimi WebBridge daemon running (`~/.kimi-webbridge/bin/kimi-webbridge status`) in the
`mira_research` Chrome profile; Python 3.10+. (`extract` also needs the `anthropic` SDK + key.)

## Outputs (in `out/`, append-only)
- `observations.jsonl` — admitted on-body observations (v0.3 schema, versioned).
- `drops.jsonl` — versioned drop log (recall instrument: `{item_id, hash, gate_decision,
  gate_version, reason}`). **Never deleted** — it's how you measure false-drop rate on thin cells.
- `images/` — downloaded pins (transient working files; not the persisted corpus — see main spec §9).
- `to_extract/` — manual-batch tasks (manual backend only).

## Versioning (baked in, per the schema doc — irreversible if skipped)
Every record carries `schema_version`, `prompt_version` (hash of the prompt file), `gate_version`.
Change the prompt or vocab → the hash changes → records are self-describing forever.

## What this does NOT do
- No rule induction (that's Stage B).
- No identity/coloring classification (coloring rides on `target_conditions` from the query).
- Does not persist image bytes into the corpus (only the hash + URL pointer).
