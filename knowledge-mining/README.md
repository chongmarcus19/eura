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
   Both **article URLs** (any blog/site that trafilatura can parse) and
   **YouTube URLs** (`youtube.com/watch`, `youtu.be`, `youtube.com/shorts`)
   are accepted — YouTube URLs are routed through the captions API
   (English manual preferred, English auto fallback). Videos with no
   captions or with captions disabled are skipped with a logged reason.

## Usage

Process all URLs in `sources/urls.txt`:

```sh
python extract.py
```

Or with explicit paths:

```sh
python extract.py --urls sources/urls.txt --output output/entries.jsonl
```

### Flags

| Flag | Default | Purpose |
| --- | --- | --- |
| `--urls PATH` | `sources/urls.txt` | input file with one URL per line |
| `--output PATH` | `output/entries.jsonl` | JSONL output (created if missing, appended otherwise) |
| `--prompt PATH` | `prompts/rule_extraction.txt` | system prompt file |
| `--model MODEL` | `claude-sonnet-4-6` | Anthropic model id |
| `--limit N` | (no limit) | only process the first N URLs |
| `--dry-run` | off | fetch + clean articles, print what would be sent, don't call the API |

### Iterating

- **Edit the prompt:** modify [prompts/rule_extraction.txt](prompts/rule_extraction.txt)
  and re-run. Send the same prompt many times with `--limit 1` while you
  tune it.
- **Try without spending tokens:** add `--dry-run` to confirm fetch +
  extraction work for new URLs before paying for API calls.
- **Add more URLs:** edit [sources/urls.txt](sources/urls.txt). Already-mined
  URLs aren't tracked — re-running will produce duplicate entries. Move or
  rename `output/entries.jsonl` between runs if you want clean batches.

## Output

`output/entries.jsonl` — one JSON rule per line. Each line conforms to:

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
cat output/entries.jsonl | python -m json.tool --json-lines
```

`output/extraction_errors.log` — invalid rules, parse failures, fetch
skips, and API errors are appended here with the source URL and reason.
Check this after each run.

## What this tool deliberately does *not* do

- No deduplication — review is human.
- No retrieval, embeddings, or DB integration — out of scope.
- No auto-categorization or post-processing beyond schema validation —
  human review is the next step.
- No UI — CLI only.
