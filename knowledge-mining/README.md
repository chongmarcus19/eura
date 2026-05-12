# Knowledge Mining

One-off internal CLI for mining fashion blog articles into structured JSON
rules that feed Eura's coaching knowledge base. Isolated from the main
backend — has its own dependencies and lives entirely under
`knowledge-mining/`.

## Setup

1. Create a `.env` file in this directory with your API key:

   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```

2. Install dependencies (use a venv if you like):

   ```sh
   pip install -r requirements.txt
   ```

3. Fill in the extraction prompt at [prompts/rule_extraction.txt](prompts/rule_extraction.txt).
   This is the system prompt sent to Claude. Leave the placeholder there
   until you're ready.

4. Add source URLs (one per line) to [sources/urls.txt](sources/urls.txt).
   Lines starting with `#` are comments. Blank lines are skipped.
   Three input types are accepted:
   - **Article URLs** — any blog/site that trafilatura can parse.
   - **YouTube URLs** — `youtube.com/watch`, `youtu.be`, `youtube.com/shorts`
     are routed through the captions API (English manual preferred, English
     auto fallback). Videos with no captions or with captions disabled are
     skipped with a logged reason.
   - **Local transcripts** — for any source you've already grabbed text for
     (PBS videos, podcasts, scanned articles, etc.). Drop the `.txt` under
     [sources/transcripts/](sources/transcripts/) and reference it from
     `urls.txt` as `transcript:<filename>` (e.g.
     `transcript:streetwear-origins-pbs.txt`). The first lines of the file
     must be YAML frontmatter giving the source's original `url`, plus
     optional `title` and `author`:

     ```
     ---
     url: https://www.pbs.org/video/the-surprising-origins-of-streetwear-llrzyu/
     title: The Surprising Origins of Streetwear
     author: PBS Voices — Outside the Lyrics
     ---
     <transcript text>
     ```

## Usage

Process all URLs in `sources/urls.txt`:

```sh
python extract.py
```

Or with explicit paths:

```sh
python extract.py --urls sources/urls.txt --output output/current/entries.jsonl
```

### Flags

| Flag | Default | Purpose |
| --- | --- | --- |
| `--urls PATH` | `sources/urls.txt` | input file with one URL per line |
| `--output PATH` | `output/current/entries.jsonl` | JSONL output (created if missing, appended otherwise) |
| `--prompt PATH` | `prompts/rule_extraction.txt` | system prompt file |
| `--transcripts-dir PATH` | `sources/transcripts` | directory holding transcript `.txt` files |
| `--model MODEL` | `claude-sonnet-4-6` | Anthropic model id |
| `--limit N` | (no limit) | only process the first N URLs |
| `--force` | off | re-mine URLs that already have rules in `entries.jsonl` (default skips them) |
| `--dry-run` | off | fetch + clean articles, print what would be sent, don't call the API |

### Iterating

- **Edit the prompt:** modify [prompts/rule_extraction.txt](prompts/rule_extraction.txt)
  and re-run. Send the same prompt many times with `--limit 1` while you
  tune it.
- **Try without spending tokens:** add `--dry-run` to confirm fetch +
  extraction work for new URLs before paying for API calls.
- **Add more URLs:** edit [sources/urls.txt](sources/urls.txt). Re-runs are
  cheap — URLs that already produced at least one rule in
  `output/current/entries.jsonl` are auto-skipped. Failures (short text, paywall,
  network errors) are *not* recorded and will be retried on the next run.
  Pass `--force` to re-mine everything (e.g., after editing the prompt and
  wanting fresh rules across the whole corpus — usually nicer to first move
  the old `entries.jsonl` aside so old + new rules don't intermingle).

## Output

`output/current/entries.jsonl` — one JSON rule per line. Each line conforms to:

```jsonc
{
  "domain": "color_application",         // one of 10 enum values
  "rule": "undertone_alignment",          // snake_case identifier
  "guidance": "...",                       // non-empty
  "reasoning": "...",                      // non-empty
  "severity": "strong_preference",         // one of 4 enum values
  "conditions": { ... },                   // optional
  "exceptions": [ ... ],                   // optional
  "tags": [ ... ],                         // optional
  "id": "uuid4",                           // added by the tool
  "source": {
    "url": "https://...",
    "title": "...",
    "author": "...",
    "extracted_at": "2026-04-29T12:34:56+00:00"
  }
}
```

Review by reading the file directly — it's human-readable, one rule per
line. To pretty-print:

```sh
cat output/current/entries.jsonl | python -m json.tool --json-lines
```

`output/current/extraction_errors.log` — invalid rules, parse failures, fetch
skips, and API errors are appended here with the source URL and reason.
Check this after each run.

`output/current/library.md` — auto-regenerated each run (unless `--dry-run`).
Human-readable index of every rule grouped by source, with a domain-count
summary at the top. Skim this to review what's been mined and where it
came from.

`output/current/by_source.json` — auto-regenerated each run. Programmatic index
keyed by source URL: `{ url: { title, author, rule_count, rules: [...] } }`.
Useful for "what did we get from this source?" queries.

Both are derived from `entries.jsonl` — that JSONL remains the source of
truth, the others are rebuilt from it on each run.

## What this tool deliberately does *not* do

- No deduplication — review is human.
- No retrieval, embeddings, or DB integration — out of scope.
- No auto-categorization or post-processing beyond schema validation —
  human review is the next step.
- No UI — CLI only.
