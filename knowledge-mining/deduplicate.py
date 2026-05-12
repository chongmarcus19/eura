#!/usr/bin/env python3
"""One-shot LLM-driven deduplication for the knowledge corpus.

Buckets entries by (domain, type), sends each bucket to Claude in one call
(with prompt caching on the system prompt), and identifies clusters of
duplicate entries plus a merged version of each cluster. Proposals are
written to output/merge_proposals.json for human review before being
applied.

Two-phase CLI:

    python deduplicate.py --propose
        Reads entries.jsonl, buckets, calls Claude per bucket, writes
        merge_proposals.json. Does NOT modify entries.jsonl.

    python deduplicate.py --apply
        Reads merge_proposals.json (possibly hand-edited), backs up
        entries.jsonl, replaces clustered entries with their merged
        version, regenerates library views.

Schema note: this script assumes each entry in entries.jsonl has a
`sources: [...]` array. Run the schema migration first if the corpus
still uses the legacy `source: {...}` singular shape."""

import argparse
import json
import os
import shutil
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import anthropic
from dotenv import load_dotenv
from tqdm import tqdm

from extract import (
    API_MAX_RETRIES,
    DEFAULT_MODEL,
    DEFAULT_OUTPUT,
    regenerate_library,
    strip_code_fences,
    validate_rule,
)

DEFAULT_PROPOSALS = "output/current/merge_proposals.json"

# Higher than the extractor's default 8000-token cap because a single dedup
# response may contain many merged_entry objects. With 46 entries in the
# largest bucket (cultural_pattern/context), worst case is ~23 clusters of
# 2 — the merged JSON for that easily exceeds 8000 tokens.
DEDUP_MAX_OUTPUT_TOKENS = 24000

DEDUP_SYSTEM_PROMPT = """You are deduplicating a corpus of fashion knowledge entries extracted from articles, video transcripts, and similar sources. Each batch you receive is a single (domain, type) bucket — entries already share schema and topic area. Your job: identify entries that capture the SAME insight and produce a single merged version per duplicate cluster.

# What counts as a duplicate

Two entries are duplicates if they communicate the same underlying mechanism, framing, or rule — even when phrased with different vocabulary, examples, or surfacing details.

Entries are NOT duplicates if they share keywords (Carhartt, quiet luxury, subcultural absorption) but make different claims or describe different mechanisms. Two entries on Carhartt that focus on (a) the WIP licensing firewall and (b) the working-class-to-luxury relay sequence are DISTINCT — same topic, different claims.

When in doubt, prefer keep_distinct. Over-merging loses signal; under-merging is recoverable later.

# How to merge

For each cluster, produce ONE merged entry that:

- Picks the strongest mechanism statement from the inputs (don't dilute)
- Picks the best eura_voice (most natural, most stylist-like, most concise)
- Synthesizes reasoning if multiple inputs add value, otherwise picks the strongest
- Combines exceptions: deduped union, dropping any redundant ones
- Combines conditions (directive) / surfaces_when (context): deduped union
- Uses one snake_case `rule` identifier — usually the one closest to the merged claim
- Sets confidence = "high" if multiple authoritative sources converge, else "medium"
- DOES NOT include id, source, or sources fields — the script attaches those

# Schema requirements

Every merged entry MUST have:

- type: matches all inputs in the cluster ("directive" or "context")
- domain: matches all inputs
- rule: snake_case identifier, non-empty
- reasoning: non-empty
- exceptions: non-empty array (no "none" / "no exceptions" / "n/a" sentinels)
- eura_voice, anti_chatgpt, source_aesthetic: non-empty strings
- confidence: "medium" or "high"

If type == "directive", also include: guidance (non-empty), conditions (non-empty object with at least one of user_attributes / occasion / taste_direction populated), severity ("rule" / "strong_preference" / "suggestion" / "context_dependent")

If type == "context", also include: insight (non-empty), surfaces_when (non-empty array of triggers), current_as_of

# Output

Return ONLY a JSON object (no preamble, no code fences, no commentary):

{
  "clusters": [
    {
      "input_ids": ["uuid_a", "uuid_b"],
      "rationale": "One sentence on why these are the same insight and what the merge preserves.",
      "merged_entry": { ... full schema, no id/sources ... }
    }
  ],
  "solo_ids": ["uuid_c", "uuid_d", ...]
}

# CRITICAL: ids are UUIDs, not rule names

Each entry in the input is shown like this:

    --- id: 48cb5904-c583-40a6-9160-b965d3303b39 ---
    {"type": "context", "rule": "subcultural_absorption_pipeline", ...}

The `id` is the UUID after `--- id:`. The `rule` field inside the JSON is a snake_case label, NOT an id.

When you reference an entry in input_ids or solo_ids, use the UUID. NEVER use the `rule` field. Mixing them up will fail validation and waste the entire batch.

# Coverage (strict)

- Every input id appears EXACTLY ONCE — either in one cluster's input_ids OR in solo_ids. Never both. Never in two different clusters. Never twice in the same cluster.
- Before returning, count: number of ids you consumed in clusters + number in solo_ids must equal the total entry count given.
- Cluster size is at least 2.
- If no entries are duplicates: {"clusters": [], "solo_ids": [...all ids...]}."""


# ---- Loading and bucketing ----------------------------------------------


def load_entries(entries_path: Path) -> list[dict]:
    if not entries_path.exists():
        return []
    out: list[dict] = []
    with open(entries_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def bucket_entries(entries: list[dict]) -> dict[tuple, list[dict]]:
    """Group by (domain, type). Skips entries missing either field — those
    are malformed and shouldn't be sent to the merge LLM."""
    buckets: dict[tuple, list[dict]] = {}
    for e in entries:
        key = (e.get("domain"), e.get("type"))
        if key[0] is None or key[1] is None:
            continue
        buckets.setdefault(key, []).append(e)
    return buckets


def format_entry_for_prompt(e: dict) -> str:
    """Render a single entry as JSON for the user message, omitting
    fields the LLM doesn't need to see (id is shown separately, sources
    are noise for the merge decision)."""
    omit = {"id", "sources"}
    clean = {k: v for k, v in e.items() if k not in omit}
    return json.dumps(clean, ensure_ascii=False, indent=2)


def build_user_message(bucket: list[dict]) -> str:
    domain, type_ = bucket[0]["domain"], bucket[0]["type"]
    lines = [
        f"Bucket: domain={domain!r} type={type_!r}",
        f"Total entries: {len(bucket)}",
        "",
    ]
    for e in bucket:
        lines.append(f"--- id: {e['id']} ---")
        lines.append(format_entry_for_prompt(e))
        lines.append("")
    return "\n".join(lines)


# ---- LLM call and response validation ----------------------------------


def call_streaming(
    client: anthropic.Anthropic,
    model: str,
    system_prompt: str,
    user_message: str,
    max_tokens: int,
) -> str:
    """Streaming variant of extract.call_anthropic. Required because the
    Anthropic SDK preemptively rejects non-streaming calls with high
    max_tokens (could exceed the 10-minute non-streaming limit).

    Same retry semantics as the extractor's helper. Caches the system
    prompt across calls."""
    backoff = 2.0
    last_err: Optional[Exception] = None
    for attempt in range(1, API_MAX_RETRIES + 1):
        try:
            parts: list[str] = []
            with client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                system=[
                    {
                        "type": "text",
                        "text": system_prompt,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": user_message}],
            ) as stream:
                for chunk in stream.text_stream:
                    parts.append(chunk)
            return "".join(parts)
        except (
            anthropic.RateLimitError,
            anthropic.APIConnectionError,
            anthropic.InternalServerError,
        ) as e:
            last_err = e
            if attempt == API_MAX_RETRIES:
                break
            time.sleep(backoff)
            backoff *= 2
    assert last_err is not None
    raise last_err


def parse_dedup_response(text: str) -> Optional[dict]:
    """Parse the JSON object Claude returns. Returns None if unparseable.

    Handles the case where the model emits MULTIPLE top-level JSON objects
    in one response — usually because it self-corrected mid-output ('Wait,
    I made a mistake, let me redo') and emitted a corrected version inside
    a separate code fence. When this happens, the LAST valid object that
    has the dedup output shape (clusters + solo_ids) is the intended
    final answer.

    Scans the raw response (NOT strip_code_fences first) because the
    correction often lives in a second fence that strip_code_fences would
    discard."""
    decoder = json.JSONDecoder()
    last_dedup_shaped: Optional[dict] = None
    last_any: Optional[dict] = None
    pos = 0
    while pos < len(text):
        while pos < len(text) and text[pos] not in "{[":
            pos += 1
        if pos >= len(text):
            break
        try:
            obj, end = decoder.raw_decode(text, pos)
            if isinstance(obj, dict):
                last_any = obj
                if "clusters" in obj and "solo_ids" in obj:
                    last_dedup_shaped = obj
            pos = end
        except json.JSONDecodeError:
            pos += 1
    return last_dedup_shaped or last_any


def salvage_coverage(response: dict, bucket_ids: set[str]) -> dict:
    """Repair common Sonnet bookkeeping errors so the substantive merge
    judgment can still be used. Mutates and returns response.

    Rules:
    - For ids appearing in multiple clusters: keep earliest, drop later.
    - For ids in both a cluster and solo: keep in cluster, drop from solo.
    - For ids appearing twice in the same place: dedupe.
    - Clusters that drop below 2 input_ids get dissolved; surviving id
      moves to solo.
    - Bucket ids missing from the response get appended to solo.
    - Anything not in bucket_ids gets dropped.

    The substance (cluster groupings + merged_entry content) is preserved.
    Only the bookkeeping is fixed."""
    seen: dict[str, str] = {}  # id → first location

    clusters = response.get("clusters") or []
    for i, c in enumerate(clusters):
        deduped: list[str] = []
        for rid in c.get("input_ids") or []:
            if rid in bucket_ids and rid not in seen:
                seen[rid] = f"cluster[{i}]"
                deduped.append(rid)
        c["input_ids"] = deduped

    kept_clusters: list[dict] = []
    dissolved_ids: list[str] = []
    for c in clusters:
        if len(c.get("input_ids") or []) < 2:
            dissolved_ids.extend(c.get("input_ids") or [])
        else:
            kept_clusters.append(c)

    new_solo: list[str] = []
    for rid in response.get("solo_ids") or []:
        if rid in bucket_ids and rid not in seen:
            seen[rid] = "solo"
            new_solo.append(rid)
    for rid in dissolved_ids:
        if rid in seen and seen[rid] != "solo":
            seen[rid] = "solo"
            new_solo.append(rid)

    missing = bucket_ids - set(seen.keys())
    new_solo.extend(missing)

    response["clusters"] = kept_clusters
    response["solo_ids"] = new_solo
    response["_salvage_stats"] = {
        "dissolved_clusters": len(clusters) - len(kept_clusters),
        "filled_missing": len(missing),
    }
    return response


def salvage_missing_type(response: dict, bucket_type: str) -> int:
    """Sonnet occasionally omits the `type` field on a merged_entry even
    though the bucket has only one type. Inject it. Returns swap count."""
    swaps = 0
    for cluster in response.get("clusters") or []:
        merged = cluster.get("merged_entry")
        if isinstance(merged, dict) and not merged.get("type"):
            merged["type"] = bucket_type
            swaps += 1
    return swaps


def salvage_rule_name_ids(response: dict, rule_to_id: dict[str, str]) -> int:
    """Sonnet sometimes confuses `id` (UUID) and `rule` (snake_case name).
    Walk solo_ids and clusters' input_ids; if any string matches a known
    rule name (and not a UUID), swap it for the corresponding UUID.
    Returns the number of swaps made — purely for logging."""
    swaps = 0
    for cluster in response.get("clusters") or []:
        ids = cluster.get("input_ids") or []
        for i, rid in enumerate(ids):
            if rid in rule_to_id and rid not in rule_to_id.values():
                ids[i] = rule_to_id[rid]
                swaps += 1
    solo = response.get("solo_ids") or []
    for i, rid in enumerate(solo):
        if rid in rule_to_id and rid not in rule_to_id.values():
            solo[i] = rule_to_id[rid]
            swaps += 1
    return swaps


def validate_dedup_response(
    response: dict, bucket_ids: set[str]
) -> tuple[bool, list[str]]:
    """Returns (is_valid, list_of_errors). Coverage check: every bucket id
    must appear exactly once across clusters' input_ids and solo_ids."""
    errors: list[str] = []
    if not isinstance(response, dict):
        return False, ["response is not an object"]

    clusters = response.get("clusters", [])
    solo_ids = response.get("solo_ids", [])
    if not isinstance(clusters, list):
        errors.append("clusters is not a list")
    if not isinstance(solo_ids, list):
        errors.append("solo_ids is not a list")
    if errors:
        return False, errors

    seen: dict[str, str] = {}  # id → where (cluster_idx or "solo")

    for i, cluster in enumerate(clusters):
        if not isinstance(cluster, dict):
            errors.append(f"cluster[{i}] is not an object")
            continue
        input_ids = cluster.get("input_ids", [])
        if not isinstance(input_ids, list) or len(input_ids) < 2:
            errors.append(f"cluster[{i}] input_ids must be a list of >=2")
            continue
        for rid in input_ids:
            if rid in seen:
                errors.append(
                    f"cluster[{i}] id {rid!r} duplicated (also in {seen[rid]!r})"
                )
                continue
            if rid not in bucket_ids:
                errors.append(f"cluster[{i}] id {rid!r} not in bucket")
                continue
            seen[rid] = f"cluster[{i}]"
        merged = cluster.get("merged_entry")
        if not isinstance(merged, dict):
            errors.append(f"cluster[{i}] merged_entry is not an object")
            continue
        verr = validate_rule(merged)
        if verr is not None:
            errors.append(f"cluster[{i}] merged_entry invalid: {verr}")

    for rid in solo_ids:
        if rid in seen:
            errors.append(f"solo id {rid!r} duplicated (also in {seen[rid]!r})")
            continue
        if rid not in bucket_ids:
            errors.append(f"solo id {rid!r} not in bucket")
            continue
        seen[rid] = "solo"

    missing = bucket_ids - seen.keys()
    if missing:
        errors.append(f"missing coverage for ids: {sorted(missing)}")

    return len(errors) == 0, errors


# ---- Propose phase -----------------------------------------------------


def propose(args) -> int:
    load_dotenv()
    entries_path = Path(args.output)
    proposals_path = Path(args.proposals)

    entries = load_entries(entries_path)
    if not entries:
        print(f"error: no entries in {entries_path}", file=sys.stderr)
        return 1

    buckets = bucket_entries(entries)
    print(f"Loaded {len(entries)} entries across {len(buckets)} (domain, type) buckets:")
    for (domain, type_), bucket in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        print(f"  {domain:<25} {type_:<10} {len(bucket):>3} entries")
    print()

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("error: ANTHROPIC_API_KEY not set", file=sys.stderr)
        return 1
    client = anthropic.Anthropic(api_key=api_key, max_retries=2)

    bucket_items = sorted(buckets.items(), key=lambda kv: -len(kv[1]))
    if args.limit is not None:
        bucket_items = bucket_items[: args.limit]

    all_clusters: list[dict] = []
    all_solo_ids: list[str] = []
    skipped_buckets: list[tuple] = []
    traces_path = Path(args.proposals).parent / "dedup_traces.jsonl"

    # If --reuse-traces, build a (domain, type) → response_text lookup from
    # any existing traces. We use the LATEST trace per bucket if there are
    # multiple, since later runs incorporated prompt improvements.
    trace_cache: dict[tuple, str] = {}
    if args.reuse_traces and traces_path.exists():
        with open(traces_path, "r", encoding="utf-8") as tf:
            for line in tf:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                key = (rec.get("domain"), rec.get("type"))
                trace_cache[key] = rec.get("response", "")
        print(f"--reuse-traces: loaded {len(trace_cache)} cached responses\n")

    for (domain, type_), bucket in tqdm(bucket_items, desc="buckets"):
        bucket_ids = {e["id"] for e in bucket}
        rule_to_id = {e.get("rule"): e["id"] for e in bucket if e.get("rule")}
        if len(bucket) < 2:
            all_solo_ids.extend(bucket_ids)
            continue

        cached = trace_cache.get((domain, type_)) if args.reuse_traces else None
        if cached:
            tqdm.write(f"  using cached trace for {domain}/{type_} (skipping API call)")
            response_text = cached
        else:
            user_msg = build_user_message(bucket)
            try:
                response_text = call_streaming(
                    client,
                    args.model,
                    DEDUP_SYSTEM_PROMPT,
                    user_msg,
                    max_tokens=DEDUP_MAX_OUTPUT_TOKENS,
                )
            except Exception as e:
                tqdm.write(f"[skip] bucket {(domain, type_)}: API error {e}")
                skipped_buckets.append((domain, type_))
                all_solo_ids.extend(bucket_ids)
                continue

            # Always persist the raw response so a downstream validation
            # failure never costs us the API call again. Append, don't overwrite.
            with open(traces_path, "a", encoding="utf-8") as tf:
                tf.write(json.dumps({
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "domain": domain,
                    "type": type_,
                    "model": args.model,
                    "bucket_size": len(bucket),
                    "response": response_text,
                }, ensure_ascii=False) + "\n")

        parsed = parse_dedup_response(response_text)
        if parsed is None:
            tqdm.write(f"[skip] bucket {(domain, type_)}: JSON parse failure (raw saved to traces)")
            skipped_buckets.append((domain, type_))
            all_solo_ids.extend(bucket_ids)
            continue

        n_swapped = salvage_rule_name_ids(parsed, rule_to_id)
        if n_swapped:
            tqdm.write(f"  salvaged {n_swapped} rule-name → UUID swap(s) for {domain}/{type_}")

        n_typed = salvage_missing_type(parsed, type_)
        if n_typed:
            tqdm.write(f"  salvaged {n_typed} missing-type injection(s) for {domain}/{type_}")

        salvage_coverage(parsed, bucket_ids)
        sstats = parsed.get("_salvage_stats", {})
        if sstats.get("dissolved_clusters") or sstats.get("filled_missing"):
            tqdm.write(
                f"  coverage salvage: dissolved={sstats.get('dissolved_clusters', 0)} "
                f"filled={sstats.get('filled_missing', 0)}"
            )
        parsed.pop("_salvage_stats", None)

        ok, errs = validate_dedup_response(parsed, bucket_ids)
        if not ok:
            tqdm.write(f"[skip] bucket {(domain, type_)}: validation failed after salvage (raw saved to traces)")
            for err in errs[:5]:
                tqdm.write(f"    {err}")
            skipped_buckets.append((domain, type_))
            all_solo_ids.extend(bucket_ids)
            continue

        clusters = parsed.get("clusters", [])
        for c in clusters:
            c["bucket"] = {"domain": domain, "type": type_}
        all_clusters.extend(clusters)
        all_solo_ids.extend(parsed.get("solo_ids", []))
        merged_count = len(clusters)
        merged_entries = sum(len(c["input_ids"]) for c in clusters)
        tqdm.write(
            f"[ok] {domain}/{type_}: {len(bucket)} → "
            f"{merged_count} clusters ({merged_entries} entries) + "
            f"{len(parsed.get('solo_ids', []))} solo"
        )

    proposals = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "input_count": len(entries),
        "skipped_buckets": [
            {"domain": d, "type": t} for (d, t) in skipped_buckets
        ],
        "clusters": all_clusters,
        "solo_ids": all_solo_ids,
    }

    proposals_path.parent.mkdir(parents=True, exist_ok=True)
    with open(proposals_path, "w", encoding="utf-8") as f:
        json.dump(proposals, f, indent=2, ensure_ascii=False)

    print()
    print(f"Input entries:       {len(entries)}")
    print(f"Clusters proposed:   {len(all_clusters)}")
    print(f"Entries to merge:    {sum(len(c['input_ids']) for c in all_clusters)}")
    print(f"Solo entries:        {len(all_solo_ids)}")
    after = len(all_solo_ids) + len(all_clusters)
    print(f"Corpus after apply:  {after}")
    print(f"Skipped buckets:     {len(skipped_buckets)}")
    print(f"Proposals written:   {proposals_path}")
    print()
    print("Review the proposals file, then run: python deduplicate.py --apply")
    return 0


# ---- Apply phase --------------------------------------------------------


def apply_(args) -> int:
    entries_path = Path(args.output)
    proposals_path = Path(args.proposals)

    if not proposals_path.exists():
        print(f"error: proposals file not found: {proposals_path}", file=sys.stderr)
        return 1
    if not entries_path.exists():
        print(f"error: entries file not found: {entries_path}", file=sys.stderr)
        return 1

    with open(proposals_path, "r", encoding="utf-8") as f:
        proposals = json.load(f)

    entries = load_entries(entries_path)
    by_id = {e["id"]: e for e in entries}

    clusters = proposals.get("clusters", [])
    solo_ids = set(proposals.get("solo_ids", []))

    referenced_ids: set[str] = set(solo_ids)
    for c in clusters:
        for rid in c.get("input_ids", []):
            referenced_ids.add(rid)

    missing = set(by_id.keys()) - referenced_ids
    if missing:
        print(
            f"warning: {len(missing)} entries in entries.jsonl have no coverage "
            "in proposals — auto-including as solo (preserved unchanged):"
        )
        for mid in sorted(missing):
            entry = by_id.get(mid, {})
            print(f"  + {entry.get('rule', '?'):55s} ({mid})")
        solo_ids.update(missing)

    new_corpus: list[dict] = []
    extracted_at = datetime.now(timezone.utc).isoformat()

    for c in clusters:
        merged = dict(c["merged_entry"])
        verr = validate_rule(merged)
        if verr is not None:
            print(
                f"error: cluster merged_entry invalid ({verr}); "
                f"input_ids={c['input_ids']}. Aborting.",
                file=sys.stderr,
            )
            return 1
        sources: list[dict] = []
        seen_urls: set[str] = set()
        for rid in c["input_ids"]:
            entry = by_id.get(rid)
            if entry is None:
                print(
                    f"error: cluster references unknown id {rid!r}. Aborting.",
                    file=sys.stderr,
                )
                return 1
            for src in entry.get("sources") or []:
                url = (src or {}).get("url")
                if url and url not in seen_urls:
                    sources.append(src)
                    seen_urls.add(url)
        merged["id"] = str(uuid.uuid4())
        merged["sources"] = sources
        merged["merged_at"] = extracted_at
        merged["merged_from"] = list(c["input_ids"])
        new_corpus.append(merged)

    for rid in solo_ids:
        entry = by_id.get(rid)
        if entry is None:
            print(
                f"error: solo references unknown id {rid!r}. Aborting.",
                file=sys.stderr,
            )
            return 1
        new_corpus.append(entry)

    # Per-run snapshot under runs/<ts>_dedup_apply/. Backup goes inside the
    # snapshot so every apply has its rollback alongside its summary, not
    # overwriting a single output/-level backup. Snapshots live as siblings
    # of `current/`, not inside it. UTC timestamp for chronological
    # consistency across all snapshot writers.
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M")
    snapshot_dir = entries_path.parent.parent / "runs" / f"{ts}_dedup_apply"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    backup_path = snapshot_dir / "entries.jsonl.pre-dedup.bak"
    shutil.copy2(entries_path, backup_path)
    with open(entries_path, "w", encoding="utf-8") as f:
        for entry in new_corpus:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    total_rules, total_sources = regenerate_library(entries_path)
    shutil.move(str(proposals_path), str(snapshot_dir / "applied_proposals.json"))

    n_merged = sum(len(c.get("input_ids") or []) for c in clusters)
    sm: list[str] = [
        "# Dedup --apply summary",
        "",
        f"**Run timestamp:** {ts}",
        f"**Clusters merged:** {len(clusters)}",
        f"**Entries collapsed:** {n_merged} → {len(clusters)}",
        f"**Solo entries (untouched):** {len(solo_ids)}",
        f"**Corpus before:** {len(entries)}",
        f"**Corpus after:** {len(new_corpus)}",
        "",
        "## Clusters",
        "",
    ]
    for i, c in enumerate(clusters, 1):
        b = c.get("bucket") or {}
        rule = (c.get("merged_entry") or {}).get("rule", "?")
        sm.append(
            f"{i}. `{b.get('domain')}` / `{b.get('type')}` — "
            f"**{rule}** ({len(c.get('input_ids') or [])} → 1)"
        )
    (snapshot_dir / "summary.md").write_text("\n".join(sm), encoding="utf-8")

    print(f"Applied: {len(clusters)} merges, {len(solo_ids)} solo entries.")
    print(f"Corpus before:       {len(entries)}")
    print(f"Corpus after:        {len(new_corpus)}")
    print(f"Backup written:      {backup_path}")
    print(f"Library regenerated: {total_rules} rules across {total_sources} sources")
    print(f"Run snapshot:        {snapshot_dir}")
    return 0


# ---- Emit review markdown ----------------------------------------------


def emit_review(args) -> int:
    """Build a human-readable review file from merge_proposals.json that
    inlines each cluster's full context (proposed merge + originals +
    rationale). Designed to be fed to Claude Desktop or similar for a
    second-opinion pass before --apply."""
    entries_path = Path(args.output)
    proposals_path = Path(args.proposals)
    review_path = entries_path.parent / "merge_review.md"

    if not proposals_path.exists():
        print(f"error: proposals file not found: {proposals_path}", file=sys.stderr)
        return 1
    if not entries_path.exists():
        print(f"error: entries file not found: {entries_path}", file=sys.stderr)
        return 1

    with open(proposals_path, "r", encoding="utf-8") as f:
        proposals = json.load(f)
    entries = {e["id"]: e for e in load_entries(entries_path)}
    clusters = proposals.get("clusters", [])
    solo_count = len(proposals.get("solo_ids", []))
    n_merging = sum(len(c.get("input_ids") or []) for c in clusters)

    md: list[str] = []
    md.append("# Merge Review")
    md.append("")
    md.append(
        f"_Generated from `{proposals_path.name}` at "
        f"{datetime.now(timezone.utc).isoformat()}._"
    )
    md.append("")
    md.append(f"- **Clusters proposed:** {len(clusters)}")
    md.append(f"- **Entries that would merge:** {n_merging} → {len(clusters)}")
    md.append(f"- **Solo entries (untouched):** {solo_count}")
    md.append(f"- **Corpus after apply:** {len(clusters) + solo_count}")
    md.append("")
    md.append("## How to use this file")
    md.append("")
    md.append(
        "For each cluster below, the proposed merged entry is shown alongside "
        "the original entries it would combine. Decide one of:"
    )
    md.append("")
    md.append("- **Approve** — merge looks right.")
    md.append(
        "- **Split** — some inputs are duplicates, others aren't. Note which "
        "UUIDs to keep in the cluster vs move to solo."
    )
    md.append(
        "- **Reject** — not a real duplicate. Move all input UUIDs to solo, "
        "drop the cluster."
    )
    md.append("")
    md.append(
        "Apply your decisions by editing `merge_proposals.json` directly, then run "
        "`python deduplicate.py --apply`."
    )
    md.append("")
    md.append("---")
    md.append("")

    for i, c in enumerate(clusters, 1):
        bucket = c.get("bucket") or {}
        merged = c.get("merged_entry") or {}
        rule = merged.get("rule", "?")
        md.append(f"## Cluster {i}: `{rule}`")
        md.append("")
        md.append(
            f"**Bucket:** `{bucket.get('domain', '?')}` / `{bucket.get('type', '?')}` "
            f"&nbsp;&nbsp; **Size:** {len(c.get('input_ids') or [])} → 1"
        )
        md.append("")
        md.append("### Model rationale")
        md.append("")
        md.append(f"> {c.get('rationale') or '(none provided)'}")
        md.append("")
        md.append("### Proposed merged entry")
        md.append("")
        md.append("```json")
        md.append(json.dumps(merged, ensure_ascii=False, indent=2))
        md.append("```")
        md.append("")
        md.append(f"### Original entries that would be merged ({len(c.get('input_ids') or [])})")
        md.append("")
        for j, rid in enumerate(c.get("input_ids") or [], 1):
            entry = entries.get(rid)
            if entry is None:
                md.append(f"#### {j}. (UUID `{rid}` not found in entries.jsonl)")
                md.append("")
                continue
            sources = entry.get("sources") or [{}]
            src_title = (sources[0] or {}).get("title") or "(untitled)"
            src_url = (sources[0] or {}).get("url") or "(no url)"
            md.append(f"#### {j}. `{entry.get('rule', '?')}`")
            md.append("")
            md.append(f"- **id:** `{rid}`")
            md.append(f"- **Source:** {src_title} — <{src_url}>")
            if len(sources) > 1:
                md.append(
                    f"- **Note:** entry already merged from {len(sources)} sources; "
                    "additional sources omitted from header"
                )
            md.append("")
            display = {k: v for k, v in entry.items() if k not in ("id", "sources")}
            md.append("```json")
            md.append(json.dumps(display, ensure_ascii=False, indent=2))
            md.append("```")
            md.append("")
        md.append("---")
        md.append("")

    text = "\n".join(md)
    review_path.write_text(text, encoding="utf-8")
    print(f"Wrote: {review_path}")
    print(f"  {len(clusters)} clusters, {n_merging} entries to merge, {solo_count} solo")
    print(f"  {len(text):,} chars / {len(md):,} lines")
    return 0


# ---- CLI ----------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", default=DEFAULT_OUTPUT, help="entries.jsonl path"
    )
    parser.add_argument(
        "--proposals",
        default=DEFAULT_PROPOSALS,
        help="merge proposals file (input for --apply, output for --propose)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Anthropic model id")
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="(propose) process at most N (domain,type) buckets",
    )
    parser.add_argument(
        "--reuse-traces",
        action="store_true",
        help="(propose) reuse saved responses from output/dedup_traces.jsonl "
        "instead of calling the API for buckets that already have a trace. "
        "Useful for re-running salvage logic without re-spending tokens.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--propose", action="store_true", help="generate merge proposals")
    mode.add_argument(
        "--apply",
        action="store_true",
        help="apply merge proposals to entries.jsonl (with backup)",
    )
    mode.add_argument(
        "--emit-review",
        action="store_true",
        help="generate output/merge_review.md from proposals + entries (no API). "
        "Use this to feed proposals into Claude Desktop for human review.",
    )
    args = parser.parse_args()

    if args.propose:
        return propose(args)
    if args.emit_review:
        return emit_review(args)
    return apply_(args)


if __name__ == "__main__":
    sys.exit(main())
