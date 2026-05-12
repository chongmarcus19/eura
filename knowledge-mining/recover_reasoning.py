#!/usr/bin/env python3
"""Recover dropped entries from extraction_traces.jsonl.

When a mining run produces entries that fail validation only because the
model omitted the `reasoning` field, this script makes a small follow-up
API call per entry to fill in just that field, then appends the recovered
entries to entries.jsonl. Cheaper than re-mining whole articles.

Recovery is reasoning-only: entries with other validation errors are
logged to extraction_errors.log and skipped — those need a fresh
extraction.

Idempotent: entries already present in entries.jsonl (matched by
(source.url, rule)) are skipped on re-runs."""

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from tqdm import tqdm

from extract import (
    DEFAULT_MODEL,
    DEFAULT_OUTPUT,
    ERROR_LOG_NAME,
    call_anthropic,
    find_parent_extract_snapshot,
    patch_extract_snapshot_with_recovered,
    regenerate_library,
    setup_error_logger,
    strip_code_fences,
    validate_rule,
)

DEFAULT_TRACES = "output/current/extraction_traces.jsonl"

REASONING_SYSTEM_PROMPT = """You are filling in a single missing field for a fashion knowledge entry that was already extracted from a source article. Your job: produce the `reasoning` field.

Reasoning is a 1-3 sentence explanation of why this entry is worth Eura (a fashion AI style coach for men) knowing, explicitly relative to what a generic LLM would already say. It must identify the specific mechanism, framing, or insight that distinguishes Eura's take from a default LLM response.

Do NOT restate or summarize the entry's content. Do NOT echo the guidance, insight, or eura_voice. Reasoning answers a different question: "what does this entry give Eura that a generic LLM response would already cover anyway?"

If you cannot articulate the difference — i.e., the entry is too generic to differentiate from a default LLM answer — output {"reasoning": null}.

Output ONLY a JSON object: {"reasoning": "..."}

No preamble, no code fences, no explanation."""


def load_existing_keys(entries_path: Path) -> set:
    """Set of (source_url, rule_name) for entries already in entries.jsonl.

    Each entry has a `sources` array; we register a key for every (url, rule)
    pair so a recovered entry isn't re-added if any of its source URLs already
    contributed to a rule with the same name."""
    existing: set = set()
    if not entries_path.exists():
        return existing
    with open(entries_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            rule = e.get("rule")
            for src in e.get("sources") or []:
                url = (src or {}).get("url")
                if url and rule:
                    existing.add((url, rule))
    return existing


def load_source_lookup(entries_path: Path) -> dict:
    """Map source_url → {title, author} drawn from existing entries.

    For URLs that had at least one successful extraction, we can reuse the
    title/author on recovered entries from the same URL. URLs where every
    entry failed (e.g., PBS) won't be in this lookup; recovered entries
    fall back to title=None / author=None."""
    lookup: dict = {}
    if not entries_path.exists():
        return lookup
    with open(entries_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            for src in e.get("sources") or []:
                url = (src or {}).get("url")
                if url and url not in lookup:
                    lookup[url] = {
                        "title": src.get("title"),
                        "author": src.get("author"),
                    }
    return lookup


def reasoning_recoverable(entry: dict) -> bool:
    """True iff entry would validate after filling in `reasoning`."""
    if not isinstance(entry, dict):
        return False
    if entry.get("reasoning"):
        return False
    test = {**entry, "reasoning": "placeholder reasoning text for validation only."}
    return validate_rule(test) is None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", default=DEFAULT_TRACES, help="extraction_traces.jsonl path")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="entries.jsonl to append to")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Anthropic model id")
    parser.add_argument("--limit", type=int, default=None, help="recover at most N entries")
    parser.add_argument(
        "--since",
        default=None,
        help="only consider traces with timestamp >= this ISO 8601 string "
        "(e.g., 2026-05-09T21:00). Useful when older traces' candidates have "
        "since been merged via deduplicate.py — re-recovering them would "
        "create duplicates of already-merged entries.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be recovered, don't call the API",
    )
    args = parser.parse_args()

    load_dotenv()

    traces_path = Path(args.traces)
    output_path = Path(args.output)
    error_log_path = output_path.parent / ERROR_LOG_NAME

    if not traces_path.exists():
        print(f"error: traces file not found: {traces_path}", file=sys.stderr)
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    error_logger = setup_error_logger(error_log_path)

    existing_keys = load_existing_keys(output_path)
    source_lookup = load_source_lookup(output_path)

    recoverable: list[tuple[dict, str]] = []
    seen_in_pass: set = set()
    already_present = 0
    not_recoverable = 0
    parse_failures = 0

    skipped_old = 0
    with open(traces_path, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                trace = json.loads(line)
            except json.JSONDecodeError:
                parse_failures += 1
                continue
            if args.since and (trace.get("timestamp") or "") < args.since:
                skipped_old += 1
                continue
            url = trace.get("url")
            response_text = trace.get("response", "")
            if not url or not response_text:
                continue
            try:
                entries = json.loads(strip_code_fences(response_text))
            except json.JSONDecodeError:
                error_logger.warning(
                    "recovery: trace line %d JSON parse failure for url=%s", line_num, url
                )
                parse_failures += 1
                continue
            if not isinstance(entries, list):
                continue
            for entry in entries:
                rule = (entry or {}).get("rule") if isinstance(entry, dict) else None
                if not rule:
                    continue
                key = (url, rule)
                if key in existing_keys or key in seen_in_pass:
                    already_present += 1
                    continue
                if reasoning_recoverable(entry):
                    recoverable.append((entry, url))
                    seen_in_pass.add(key)
                else:
                    not_recoverable += 1

    print(f"Already in entries.jsonl:               {already_present}")
    print(f"Recoverable (reasoning-only missing):   {len(recoverable)}")
    print(f"Not recoverable (other errors):         {not_recoverable}")
    if args.since:
        print(f"Skipped (older than --since):           {skipped_old}")
    if parse_failures:
        print(f"Trace parse failures (logged):          {parse_failures}")

    if args.limit is not None:
        recoverable = recoverable[: args.limit]
        print(f"  (capped to first {args.limit} for this run)")

    if not recoverable:
        print("Nothing to recover.")
        return 0

    if args.dry_run:
        print()
        print("Would recover:")
        for entry, url in recoverable:
            print(f"  {entry.get('rule'):60s} ({entry.get('type')})  <-  {url}")
        return 0

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("error: ANTHROPIC_API_KEY not set (use a .env file)", file=sys.stderr)
        return 1
    client = anthropic.Anthropic(api_key=api_key, max_retries=2)

    recovered = 0
    failed = 0
    null_reasoning = 0
    extracted_at = datetime.now(timezone.utc).isoformat()
    recovered_records: list[tuple[str, dict]] = []  # (source_url, entry) for snapshot patching

    with open(output_path, "a", encoding="utf-8") as out:
        for entry, url in tqdm(recoverable, desc="recovering"):
            payload = {k: v for k, v in entry.items() if k != "reasoning"}
            user_msg = (
                f"Source URL: {url}\n\n"
                "Entry (needs reasoning filled in):\n"
                f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
            )
            try:
                response_text = call_anthropic(
                    client, args.model, REASONING_SYSTEM_PROMPT, user_msg
                )
            except Exception as e:
                error_logger.error(
                    "recovery: API error url=%s rule=%s err=%s",
                    url, entry.get("rule"), e,
                )
                failed += 1
                continue

            try:
                parsed = json.loads(strip_code_fences(response_text))
            except json.JSONDecodeError:
                error_logger.error(
                    "recovery: JSON parse error url=%s rule=%s raw=%s",
                    url, entry.get("rule"), response_text[:500],
                )
                failed += 1
                continue

            reasoning = parsed.get("reasoning") if isinstance(parsed, dict) else None
            if reasoning is None:
                null_reasoning += 1
                error_logger.info(
                    "recovery: model returned null reasoning (entry deemed too generic) "
                    "url=%s rule=%s", url, entry.get("rule"),
                )
                continue
            if not isinstance(reasoning, str) or not reasoning.strip():
                error_logger.warning(
                    "recovery: empty reasoning string url=%s rule=%s", url, entry.get("rule"),
                )
                failed += 1
                continue

            recovered_entry = {**entry, "reasoning": reasoning.strip()}
            err = validate_rule(recovered_entry)
            if err:
                error_logger.warning(
                    "recovery: still invalid after reasoning fill-in url=%s rule=%s err=%s",
                    url, entry.get("rule"), err,
                )
                failed += 1
                continue

            src = source_lookup.get(url, {})
            recovered_entry["id"] = str(uuid.uuid4())
            recovered_entry["sources"] = [{
                "url": url,
                "title": src.get("title"),
                "author": src.get("author"),
                "extracted_at": extracted_at,
            }]
            out.write(json.dumps(recovered_entry, ensure_ascii=False) + "\n")
            recovered += 1
            recovered_records.append((url, recovered_entry))
            tqdm.write(f"[recovered] {entry.get('rule')} <- {url}")

    # Patch parent extract snapshots so they reflect the recovered entries.
    # Group recovered records by their parent extract snapshot (matched via
    # the snapshot's 'zero rules' URL list). Entries whose URL doesn't match
    # any extract snapshot are orphans — written to a recovery snapshot.
    runs_dir = output_path.parent.parent / "runs"
    by_parent: dict[Path, list[dict]] = {}
    by_parent_urls: dict[Path, set] = {}
    orphans: list[tuple[str, dict]] = []
    for url, entry in recovered_records:
        parent = find_parent_extract_snapshot(url, runs_dir)
        if parent is None:
            orphans.append((url, entry))
        else:
            by_parent.setdefault(parent, []).append(entry)
            by_parent_urls.setdefault(parent, set()).add(url)

    patched_count = 0
    for parent, entries in by_parent.items():
        if patch_extract_snapshot_with_recovered(parent, entries, by_parent_urls[parent]):
            patched_count += 1
            print(f"  patched: {parent.name} (+{len(entries)} recovered entries)")

    if orphans:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M")
        recovery_dir = runs_dir / f"{ts}_recovery"
        recovery_dir.mkdir(parents=True, exist_ok=True)
        with open(recovery_dir / "entries_delta.jsonl", "w", encoding="utf-8") as f:
            for _, e in orphans:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        with open(recovery_dir / "summary.md", "w", encoding="utf-8") as f:
            f.write(
                f"# Recovery snapshot (orphans)\n\n"
                f"**Run timestamp:** {ts}\n"
                f"**Recovered entries:** {len(orphans)}\n\n"
                "These entries were recovered from traces whose source URLs do not "
                "appear in any existing extract snapshot's 'zero rules' list — likely "
                "because the extract snapshot was deleted or never created.\n"
            )
        print(f"  orphan recovery snapshot: {recovery_dir.name} ({len(orphans)} entries)")

    print()
    print(f"Recovered:       {recovered}")
    print(f"Null reasoning:  {null_reasoning}  (model judged entry too generic to differentiate)")
    print(f"Failed:          {failed}")
    print(f"Snapshots patched: {patched_count}")
    if orphans:
        print(f"Orphans:         {len(orphans)} (own recovery snapshot)")

    total_rules, total_sources = regenerate_library(output_path)
    print(
        f"Library:         {output_path.parent / 'library.md'} "
        f"({total_rules} rules across {total_sources} sources)"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
