#!/usr/bin/env python3
"""Mine fashion blog articles into structured JSON rules for Eura's knowledge base."""

import argparse
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import anthropic
import trafilatura
from dotenv import load_dotenv
from tqdm import tqdm
from youtube_transcript_api import YouTubeTranscriptApi

VALID_DOMAINS = {
    "color_application",
    "proportion",
    "fabric",
    "occasion",
    "footwear",
    "layering",
    "accessories",
    "brand_positioning",
    "trend_lifecycle",
    "aesthetic_framework",
    "cultural_reference",
    "cultural_pattern",
    "fit",
}

VALID_TYPES = {"directive", "context"}

VALID_SEVERITIES = {"rule", "strong_preference", "suggestion", "context_dependent"}

VALID_CONFIDENCE = {"medium", "high"}

# Field sets are discriminated on `type` to match the prompt's two-shape schema:
# directive entries carry guidance/conditions/severity; context entries carry
# insight/surfaces_when/current_as_of. Everything else is shared.
_SHARED_REQUIRED_FIELDS = frozenset({
    "type",
    "domain",
    "rule",
    "reasoning",
    "exceptions",
    "eura_voice",
    "anti_chatgpt",
    "source_aesthetic",
    "confidence",
})

DIRECTIVE_REQUIRED_FIELDS = _SHARED_REQUIRED_FIELDS | frozenset({
    "guidance",
    "conditions",
    "severity",
})

CONTEXT_REQUIRED_FIELDS = _SHARED_REQUIRED_FIELDS | frozenset({
    "insight",
    "surfaces_when",
    "current_as_of",
})

_SHARED_NONEMPTY_STRINGS = (
    "rule",
    "reasoning",
    "eura_voice",
    "anti_chatgpt",
    "source_aesthetic",
)

# Escape-hatch values the model uses to dodge real conditioning. Reject these
# at the validator so prompt drift back toward universal rules is visible.
_BANNED_CONDITION_VALUES = {"all"}
_BANNED_EXCEPTION_VALUES = {"no exceptions", "none", "n/a"}

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_URLS = "sources/urls.txt"
DEFAULT_OUTPUT = "output/current/entries.jsonl"
DEFAULT_PROMPT = "prompts/rule_extraction.txt"
DEFAULT_TRANSCRIPTS_DIR = "sources/transcripts"
ERROR_LOG_NAME = "extraction_errors.log"
TRANSCRIPT_PREFIX = "transcript:"

USER_AGENT = "Mozilla/5.0 (compatible; EuraKnowledgeMining/1.0)"
FETCH_TIMEOUT = 30
MAX_FETCH_RETRIES = 3
MIN_TEXT_LEN = 500
MAX_OUTPUT_TOKENS = 8000
API_MAX_RETRIES = 3


_JSON_FENCE_RE = re.compile(r"```json\s*\n?(.*?)\n?```", re.DOTALL)
_ANY_FENCE_RE = re.compile(r"```\s*\n?(.*?)\n?```", re.DOTALL)


def setup_error_logger(error_log_path: Path) -> logging.Logger:
    error_log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(error_log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log = logging.getLogger("knowledge_mining.errors")
    log.setLevel(logging.WARNING)
    log.addHandler(handler)
    log.propagate = False
    return log


def read_urls(path: Path) -> list[str]:
    urls: list[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            urls.append(stripped)
    return urls


def build_corpus_digest(entries_path: Path, max_summary_chars: int = 140) -> str:
    """Build a per-domain digest of existing rules. Appended to the cached
    system prompt so the model can avoid re-extracting mechanisms already
    in the corpus.

    Format per entry: `rule_name` — anti_chatgpt-or-insight one-liner.
    Bucketed by `domain` because that's the granularity the model uses
    when assigning a new entry; the model checks the relevant section
    rather than the entire corpus.

    Empty string if entries.jsonl doesn't exist or has no usable entries.
    Built once per run (not per URL), so prompt caching stays warm across
    the whole batch."""
    if not entries_path.exists():
        return ""

    by_domain: dict[str, list[dict]] = {}
    with open(entries_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            domain = e.get("domain")
            if not domain:
                continue
            by_domain.setdefault(domain, []).append(e)

    if not by_domain:
        return ""

    lines: list[str] = [
        "",
        "## Corpus coverage check (READ BEFORE EXTRACTING)",
        "",
        "The corpus already contains the rules listed below, organized by `domain`. "
        "Before producing any entry, check the section for the domain you're about "
        "to assign. If your candidate covers the same underlying mechanism as an "
        "existing rule — even with different vocabulary, examples, or surfacing "
        "details — DROP IT. Do not produce a near-duplicate.",
        "",
        "When in doubt, prefer NOT to extract. A genuinely novel mechanism justifies "
        "a new entry; a different angle on a known mechanism does not. Redundant "
        "entries waste extraction tokens and create downstream dedup work.",
        "",
        "Format: `rule_name` — one-line differentiation summary.",
        "",
    ]
    for domain in sorted(by_domain.keys()):
        rules = sorted(by_domain[domain], key=lambda x: x.get("rule") or "")
        lines.append(f"### {domain} ({len(rules)})")
        lines.append("")
        for e in rules:
            rule = e.get("rule") or "?"
            summary = (
                e.get("anti_chatgpt")
                or e.get("insight")
                or e.get("guidance")
                or ""
            )
            summary_oneline = " ".join(summary.split())
            if len(summary_oneline) > max_summary_chars:
                summary_oneline = summary_oneline[: max_summary_chars - 3] + "..."
            lines.append(f"- `{rule}` — {summary_oneline}")
        lines.append("")

    return "\n".join(lines)


def load_processed_urls(output_path: Path) -> set[str]:
    """Return the set of source URLs that already have at least one validated
    rule in `entries.jsonl`. Used to skip re-mining and avoid wasted API calls.

    Each entry has a `sources` array (length 1 for unmerged entries, >1 for
    entries produced by deduplicate.py). All URLs in the array contribute
    to the skip-set — re-mining any source that already contributed to a
    rule would waste tokens.

    Failed/skipped URLs are intentionally not recorded — they cost no tokens,
    and a future run may succeed (e.g., after adding a transcript)."""
    if not output_path.exists():
        return set()
    seen: set[str] = set()
    with open(output_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rule = json.loads(line)
            except json.JSONDecodeError:
                continue
            for src in rule.get("sources") or []:
                url = (src or {}).get("url")
                if isinstance(url, str) and url:
                    seen.add(url)
    return seen


def fetch_url(url: str) -> Optional[bytes]:
    """Fetch HTML bytes. Retries up to 3x on 5xx / network errors with exponential backoff.
    Returns None on 4xx or after exhausting retries."""
    backoff = 1.0
    for attempt in range(1, MAX_FETCH_RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                tqdm.write(f"[skip] {url}: HTTP {e.code}")
                return None
            if attempt == MAX_FETCH_RETRIES:
                tqdm.write(f"[skip] {url}: HTTP {e.code} after {attempt} attempts")
                return None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == MAX_FETCH_RETRIES:
                tqdm.write(f"[skip] {url}: network error after {attempt} attempts: {e}")
                return None
        time.sleep(backoff)
        backoff *= 2
    return None


def extract_article(html: bytes) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Returns (text, title, author). Any may be None if extraction fails."""
    text = trafilatura.extract(html, include_comments=False, include_tables=False)
    title: Optional[str] = None
    author: Optional[str] = None
    try:
        metadata = trafilatura.extract_metadata(html)
        if metadata is not None:
            title = getattr(metadata, "title", None)
            author = getattr(metadata, "author", None)
    except Exception:
        pass
    return text, title, author


_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def youtube_video_id(url: str) -> Optional[str]:
    """Return the YouTube video id if `url` is a YouTube URL, else None."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return None
    host = (parsed.netloc or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return None
    if host == "youtu.be":
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid or None
    if parsed.path == "/watch":
        return urllib.parse.parse_qs(parsed.query).get("v", [None])[0]
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("shorts", "embed", "v", "live"):
        return parts[1]
    return None


def fetch_youtube_metadata(url: str) -> tuple[Optional[str], Optional[str]]:
    """Fetch (title, uploader) via YouTube oEmbed. Returns (None, None) on failure."""
    oembed = (
        "https://www.youtube.com/oembed?url="
        + urllib.parse.quote(url, safe="")
        + "&format=json"
    )
    try:
        req = urllib.request.Request(oembed, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("title"), data.get("author_name")
    except Exception:
        return None, None


def read_transcript(
    path: Path,
) -> Optional[tuple[str, Optional[str], Optional[str], str]]:
    """Read a local transcript .txt with YAML-style frontmatter.

    Frontmatter must start at the first line with `---`, end with `---`, and
    contain at minimum a `url:` key. `title:` and `author:` are optional.
    Returns (body_text, title, author, url) or None on any failure (logged)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        tqdm.write(f"[skip] transcript:{path.name}: cannot read file ({e})")
        return None

    if not raw.lstrip().startswith("---"):
        tqdm.write(
            f"[skip] transcript:{path.name}: missing frontmatter "
            "(file must start with a '---' line)"
        )
        return None

    parts = raw.split("---", 2)
    if len(parts) < 3:
        tqdm.write(
            f"[skip] transcript:{path.name}: malformed frontmatter "
            "(need a closing '---' line)"
        )
        return None

    fm_block, body = parts[1], parts[2].lstrip("\n")
    meta: dict[str, str] = {}
    for line in fm_block.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, val = line.partition(":")
        meta[key.strip().lower()] = val.strip()

    url = meta.get("url")
    if not url:
        tqdm.write(
            f"[skip] transcript:{path.name}: frontmatter missing required 'url' field"
        )
        return None

    title = meta.get("title") or None
    author = meta.get("author") or None
    return body, title, author, url


def fetch_youtube_article(
    url: str, video_id: str
) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    """Fetch transcript + metadata for a YouTube video.
    Returns (text, title, uploader) or None on failure."""
    languages = ["en", "en-US", "en-GB"]
    try:
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            segments = YouTubeTranscriptApi.get_transcript(video_id, languages=languages)
            text = " ".join(seg.get("text", "") for seg in segments).strip()
        else:
            fetched = YouTubeTranscriptApi().fetch(video_id, languages=languages)
            text = " ".join(getattr(s, "text", "") for s in fetched).strip()
    except Exception as e:
        tqdm.write(f"[skip] {url}: transcript unavailable ({type(e).__name__}: {e})")
        return None
    title, author = fetch_youtube_metadata(url)
    return text, title, author


def strip_code_fences(s: str) -> str:
    """Return the contents of the first JSON fence in `s`, falling back to any
    code fence, and finally to `s` itself. Tolerates pre/postamble — including
    a freeform candidate-summary block — around the JSON output."""
    s = s.strip()
    m = _JSON_FENCE_RE.search(s)
    if m:
        return m.group(1).strip()
    m = _ANY_FENCE_RE.search(s)
    if m:
        return m.group(1).strip()
    return s


def call_anthropic(
    client: anthropic.Anthropic,
    model: str,
    system_prompt: str,
    user_message: str,
    max_tokens: Optional[int] = None,
) -> str:
    """Call the Messages API with retry on rate-limit / transient errors.

    `max_tokens` defaults to MAX_OUTPUT_TOKENS (8000), which is right for the
    extraction path. Callers expecting longer structured output (e.g.,
    deduplicate.py, where a single response can contain many merged entries)
    should pass an explicit higher value."""
    backoff = 2.0
    last_err: Optional[Exception] = None
    for attempt in range(1, API_MAX_RETRIES + 1):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=max_tokens or MAX_OUTPUT_TOKENS,
                system=[
                    {
                        "type": "text",
                        "text": system_prompt,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": user_message}],
            )
            for block in response.content:
                if block.type == "text":
                    return block.text
            return ""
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


def validate_rule(rule: object) -> Optional[str]:
    """Return error string if invalid, None if valid.

    Validates the LLM-produced fields only — id and source are attached by
    the tool after this passes. Rejects extra fields so prompt drift
    (e.g., model invents new fields) surfaces immediately.

    Two shapes are accepted, discriminated on `type`:
    - "directive" — guidance/conditions/severity
    - "context"   — insight/surfaces_when/current_as_of"""
    if not isinstance(rule, dict):
        return "rule is not an object"

    rule_type = rule.get("type")
    if rule_type not in VALID_TYPES:
        return f"invalid or missing 'type': {rule_type!r} (must be one of {sorted(VALID_TYPES)})"

    expected_fields = (
        DIRECTIVE_REQUIRED_FIELDS if rule_type == "directive" else CONTEXT_REQUIRED_FIELDS
    )
    keys = set(rule.keys())
    missing = expected_fields - keys
    if missing:
        return f"missing required field(s) for type={rule_type!r}: {sorted(missing)}"
    extras = keys - expected_fields
    if extras:
        return f"unexpected extra field(s) for type={rule_type!r}: {sorted(extras)}"

    for field in _SHARED_NONEMPTY_STRINGS:
        value = rule[field]
        if not isinstance(value, str) or not value.strip():
            return f"field {field!r} must be a non-empty string"

    if rule["domain"] not in VALID_DOMAINS:
        return f"invalid domain: {rule['domain']!r}"
    if rule["confidence"] not in VALID_CONFIDENCE:
        return f"invalid confidence: {rule['confidence']!r}"

    exceptions = rule["exceptions"]
    if not isinstance(exceptions, list) or not exceptions:
        return "exceptions must be a non-empty array"
    for v in exceptions:
        if not isinstance(v, str) or not v.strip():
            return "exceptions contains a non-string or empty value"
        if v.strip().lower() in _BANNED_EXCEPTION_VALUES:
            return f"exceptions contains banned sentinel value {v!r}"

    if rule_type == "directive":
        if not isinstance(rule["guidance"], str) or not rule["guidance"].strip():
            return "field 'guidance' must be a non-empty string"
        if rule["severity"] not in VALID_SEVERITIES:
            return f"invalid severity: {rule['severity']!r}"
        conditions = rule["conditions"]
        if not isinstance(conditions, dict) or not conditions:
            return "conditions must be a non-empty object"
        total_condition_values = 0
        for cat, vals in conditions.items():
            if not isinstance(vals, list):
                return f"conditions[{cat!r}] must be an array"
            for v in vals:
                if not isinstance(v, str) or not v.strip():
                    return f"conditions[{cat!r}] contains a non-string or empty value"
                if v.strip().lower() in _BANNED_CONDITION_VALUES:
                    return f"conditions[{cat!r}] uses banned wildcard value {v!r}"
                total_condition_values += 1
        if total_condition_values == 0:
            return "conditions has no values across any category"
    else:  # context
        if not isinstance(rule["insight"], str) or not rule["insight"].strip():
            return "field 'insight' must be a non-empty string"
        if not isinstance(rule["current_as_of"], str) or not rule["current_as_of"].strip():
            return "field 'current_as_of' must be a non-empty string"
        surfaces = rule["surfaces_when"]
        if not isinstance(surfaces, list) or not surfaces:
            return "surfaces_when must be a non-empty array"
        for v in surfaces:
            if not isinstance(v, str) or not v.strip():
                return "surfaces_when contains a non-string or empty value"

    return None


def regenerate_library(output_path: Path) -> tuple[int, int]:
    """Rebuild library.md and by_source.json from entries.jsonl.

    Both files are derived views — entries.jsonl is the source of truth.
    Returns (rule_count, source_count). If entries.jsonl doesn't exist yet,
    writes empty stubs so the directory is in a consistent state."""
    rules: list[dict] = []
    if output_path.exists():
        with open(output_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rules.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    by_source: dict[str, dict] = {}
    domain_counts: dict[str, int] = {}
    for rule in rules:
        sources = rule.get("sources") or []
        n_sources = len(sources)
        for src in sources:
            url = (src or {}).get("url")
            if not url:
                continue
            bucket = by_source.setdefault(
                url,
                {"title": src.get("title"), "author": src.get("author"), "rules": []},
            )
            bucket["rules"].append({
                "id": rule.get("id"),
                "domain": rule.get("domain"),
                "rule": rule.get("rule"),
                "severity": rule.get("severity"),
                "guidance": rule.get("guidance") or rule.get("insight"),
                "merged_from_count": n_sources,
            })
        domain = rule.get("domain") or "unknown"
        domain_counts[domain] = domain_counts.get(domain, 0) + 1

    by_source_serialized = {
        url: {
            "title": bucket["title"],
            "author": bucket["author"],
            "rule_count": len(bucket["rules"]),
            "rules": bucket["rules"],
        }
        for url, bucket in by_source.items()
    }
    by_source_path = output_path.parent / "by_source.json"
    with open(by_source_path, "w", encoding="utf-8") as f:
        json.dump(by_source_serialized, f, indent=2, ensure_ascii=False)

    md_lines: list[str] = [
        "# Eura Knowledge Library",
        "",
        f"_Auto-regenerated from `{output_path.name}`. "
        f"{len(rules)} unique rules across {len(by_source)} sources. "
        "Rules merged from multiple sources appear under each contributing source._",
        "",
    ]
    if domain_counts:
        md_lines.append("## Domain breakdown")
        md_lines.append("")
        for domain in sorted(domain_counts.keys()):
            md_lines.append(f"- **{domain}**: {domain_counts[domain]}")
        md_lines.append("")
    md_lines.append("## Rules by source")
    md_lines.append("")
    if not by_source:
        md_lines.append("_No rules yet._")
        md_lines.append("")
    for url, bucket in sorted(
        by_source.items(),
        key=lambda kv: ((kv[1].get("title") or kv[0]).lower()),
    ):
        title = bucket.get("title") or "(untitled)"
        author = bucket.get("author") or "(unknown)"
        md_lines.append(f"### {title}")
        md_lines.append("")
        md_lines.append(f"- **Source:** <{url}>")
        md_lines.append(f"- **Author:** {author}")
        md_lines.append(f"- **Rules ({len(bucket['rules'])}):**")
        for r in bucket["rules"]:
            merged_tag = (
                f" _(merged from {r['merged_from_count']} sources)_"
                if r.get("merged_from_count", 1) > 1
                else ""
            )
            md_lines.append(
                f"  - `{r.get('domain')}` / `{r.get('severity') or 'context'}` — "
                f"**{r.get('rule')}**{merged_tag}: {r.get('guidance')}"
            )
        md_lines.append("")

    library_path = output_path.parent / "library.md"
    library_path.write_text("\n".join(md_lines), encoding="utf-8")

    return len(rules), len(by_source)


def build_extract_summary_md(
    ts: str, delta_entries: list[dict], issues: list[dict]
) -> str:
    """Build the summary.md content for an extract run snapshot.

    Three URL outcome buckets:
    - Sources contributing rules (derived from delta_entries' source URLs)
    - zero_rules: API processed the URL but no candidates passed validation
      (corpus digest caught duplicates, or model produced nothing)
    - failed / skipped: didn't reach the API or returned an error"""
    by_source: dict[str, list[dict]] = {}
    for e in delta_entries:
        url = ((e.get("sources") or [{}])[0] or {}).get("url") or "?"
        by_source.setdefault(url, []).append(e)

    by_status: dict[str, list[dict]] = {}
    for issue in issues:
        by_status.setdefault(issue["status"], []).append(issue)

    n_zero = len(by_status.get("zero_rules", []))
    n_failed = len(by_status.get("failed", [])) + len(by_status.get("skipped", []))
    n_processed = len(by_source) + n_zero + n_failed

    md: list[str] = [
        "# Extract run summary",
        "",
        f"**Run timestamp:** {ts}",
        f"**URLs processed:** {n_processed}",
        f"**Sources contributing rules:** {len(by_source)}",
        f"**New rules written:** {len(delta_entries)}",
        f"**URLs producing zero rules:** {n_zero}",
        f"**Failed / skipped URLs:** {n_failed}",
        "",
    ]

    if by_source:
        md.append("## Per-source breakdown (contributed rules)")
        md.append("")
        md.append("| Source | Title | Rules added |")
        md.append("|---|---|---|")
        for url, rules in sorted(by_source.items(), key=lambda kv: -len(kv[1])):
            title = ((rules[0].get("sources") or [{}])[0] or {}).get("title") or "?"
            md.append(f"| <{url}> | {title[:55]} | {len(rules)} |")
        md.append("")

    if n_zero:
        md.append("## URLs that produced zero rules")
        md.append("")
        md.append(
            "These URLs were successfully fetched and sent to the model, but no "
            "candidates passed validation — typically because the corpus "
            "digest caught them as duplicates of existing rules, or the model "
            "produced no extractable mechanisms from the source."
        )
        md.append("")
        for issue in by_status["zero_rules"]:
            md.append(f"- {issue['key']} — {issue.get('reason', '')}")
        md.append("")

    failed_or_skipped: list[dict] = []
    for s in ("failed", "skipped"):
        failed_or_skipped.extend(by_status.get(s, []))
    if failed_or_skipped:
        md.append("## Failed / skipped URLs")
        md.append("")
        for issue in failed_or_skipped:
            md.append(
                f"- **{issue['status']}** — {issue['key']} — "
                f"{issue.get('reason', '')}"
            )
        md.append("")

    if delta_entries:
        md.append("## Rules added (by domain)")
        md.append("")
        by_domain: dict[str, list[dict]] = {}
        for e in delta_entries:
            by_domain.setdefault(e.get("domain", "?"), []).append(e)
        for domain in sorted(by_domain.keys()):
            md.append(f"### {domain} ({len(by_domain[domain])})")
            md.append("")
            for e in by_domain[domain]:
                md.append(f"- `{e.get('type')}` — **{e.get('rule')}**")
            md.append("")

    return "\n".join(md)


def parse_issues_from_summary(summary_path: Path) -> list[dict]:
    """Reconstruct the issues list from a snapshot's summary.md.

    Reverses what build_extract_summary_md wrote: scans the 'URLs that
    produced zero rules' and 'Failed / skipped URLs' sections, returning
    the same dict shape the snapshot writer originally received."""
    if not summary_path.exists():
        return []
    text = summary_path.read_text(encoding="utf-8")
    issues: list[dict] = []
    in_zero = False
    in_failed = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## URLs that produced zero rules"):
            in_zero = True
            in_failed = False
            continue
        if stripped.startswith("## Failed / skipped URLs"):
            in_zero = False
            in_failed = True
            continue
        if stripped.startswith("## "):
            in_zero = False
            in_failed = False
            continue

        if in_zero and stripped.startswith("- "):
            content = stripped[2:]
            # Format: "url — reason" (em dash)
            parts = content.split(" — ", 1)
            if len(parts) == 2:
                issues.append(
                    {"key": parts[0].strip(), "status": "zero_rules", "reason": parts[1].strip()}
                )
        elif in_failed and stripped.startswith("- "):
            content = stripped[2:].replace("**", "")
            # Format: "status — url — reason"
            parts = content.split(" — ")
            if len(parts) >= 2:
                status = parts[0].strip()
                url = parts[1].strip()
                reason = " — ".join(parts[2:]).strip() if len(parts) > 2 else ""
                issues.append({"key": url, "status": status, "reason": reason})
    return issues


def patch_extract_snapshot_with_recovered(
    snapshot_dir: Path,
    new_entries: list[dict],
    recovered_urls: set[str],
) -> bool:
    """Append recovered entries to a snapshot's entries_delta.jsonl and
    rewrite summary.md so URLs that now contribute rules move out of the
    'zero rules' section and into the per-source breakdown.

    Returns True if the snapshot was modified."""
    delta_path = snapshot_dir / "entries_delta.jsonl"
    summary_path = snapshot_dir / "summary.md"

    existing_ids: set[str] = set()
    delta_entries: list[dict] = []
    if delta_path.exists():
        with open(delta_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("id"):
                    existing_ids.add(e["id"])
                delta_entries.append(e)

    appended: list[dict] = []
    for e in new_entries:
        if e.get("id") and e["id"] not in existing_ids:
            appended.append(e)

    if not appended:
        return False

    with open(delta_path, "a", encoding="utf-8") as f:
        for e in appended:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    delta_entries.extend(appended)

    # Filter issues: any zero_rules URL that now contributes is no longer an issue
    issues = parse_issues_from_summary(summary_path)
    new_issues = [
        i for i in issues
        if not (i["status"] == "zero_rules" and i["key"] in recovered_urls)
    ]

    # Preserve the original run timestamp from summary header
    ts = "(unknown)"
    if summary_path.exists():
        for line in summary_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("**Run timestamp:**"):
                ts = line.split("**Run timestamp:**", 1)[1].strip()
                break

    new_md = build_extract_summary_md(ts, delta_entries, new_issues)
    summary_path.write_text(new_md, encoding="utf-8")
    return True


def find_parent_extract_snapshot(url: str, runs_dir: Path) -> Optional[Path]:
    """Find the extract snapshot that originally processed this URL.

    Matches against the union of (a) URLs in the snapshot's 'zero rules'
    list and (b) URLs that contributed entries via the snapshot's
    entries_delta.jsonl. A URL that produced some rules AND had some
    candidates dropped will appear in (b), and its dropped candidates
    still belong to that snapshot's batch.

    Returns None for orphan traces (URL not in any extract snapshot)."""
    if not runs_dir.exists():
        return None
    for snapshot in sorted(runs_dir.iterdir()):
        if not snapshot.is_dir() or not snapshot.name.endswith("_extract"):
            continue
        urls: set[str] = set()
        issues = parse_issues_from_summary(snapshot / "summary.md")
        for i in issues:
            if i.get("status") == "zero_rules" and i.get("key"):
                urls.add(i["key"])
        delta_path = snapshot / "entries_delta.jsonl"
        if delta_path.exists():
            with open(delta_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    for s in e.get("sources") or []:
                        u = (s or {}).get("url")
                        if u:
                            urls.add(u)
        if url in urls:
            return snapshot
    return None


def write_extract_snapshot(
    output_path: Path,
    new_entry_ids: list[str],
    issues: list[dict],
) -> Optional[Path]:
    """Write a per-run snapshot under output/runs/<ts>_extract/.

    Contents:
    - entries_delta.jsonl: just the entries this run added (by id)
    - summary.md: per-source breakdown of new entries plus any
      failed/skipped URLs from this run

    No-op if nothing was added and no issues were recorded."""
    if not new_entry_ids and not issues:
        return None

    # UTC for filename consistency — local-time naming caused chronological
    # ordering bugs when snapshots from different writers used different zones.
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M")
    # Snapshots live as siblings of `current/`, not inside it.
    snapshot_dir = output_path.parent.parent / "runs" / f"{ts}_extract"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    new_set = set(new_entry_ids)
    delta_entries: list[dict] = []
    if new_set and output_path.exists():
        with open(output_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("id") in new_set:
                    delta_entries.append(e)

    with open(snapshot_dir / "entries_delta.jsonl", "w", encoding="utf-8") as f:
        for e in delta_entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    md_text = build_extract_summary_md(ts, delta_entries, issues)
    (snapshot_dir / "summary.md").write_text(md_text, encoding="utf-8")
    return snapshot_dir


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mine fashion articles into structured JSON rules."
    )
    parser.add_argument("--urls", default=DEFAULT_URLS, help="input file of URLs (one per line)")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="output JSONL file")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="system prompt file")
    parser.add_argument(
        "--transcripts-dir",
        default=DEFAULT_TRANSCRIPTS_DIR,
        help="directory holding transcript .txt files referenced via 'transcript:<name>'",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Anthropic model id")
    parser.add_argument("--limit", type=int, default=None, help="process at most N URLs")
    parser.add_argument(
        "--force",
        action="store_true",
        help="re-mine URLs that already have rules in entries.jsonl "
        "(default behavior is to skip them to save tokens)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="fetch and clean articles, print what would be sent, don't call API",
    )
    parser.add_argument(
        "--save-traces",
        default=True,
        action=argparse.BooleanOptionalAction,
        help="write each model response (preamble + JSON) to "
        "<output-dir>/extraction_traces.jsonl for calibration review and "
        "post-hoc re-validation. On by default; pass --no-save-traces to disable.",
    )
    args = parser.parse_args()

    load_dotenv()

    urls_path = Path(args.urls)
    output_path = Path(args.output)
    prompt_path = Path(args.prompt)
    transcripts_dir = Path(args.transcripts_dir)
    error_log_path = output_path.parent / ERROR_LOG_NAME

    if not urls_path.exists():
        print(f"error: urls file not found: {urls_path}", file=sys.stderr)
        return 1
    if not prompt_path.exists():
        print(f"error: prompt file not found: {prompt_path}", file=sys.stderr)
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    error_logger = setup_error_logger(error_log_path)

    system_prompt = prompt_path.read_text(encoding="utf-8")
    digest = build_corpus_digest(output_path)
    if digest:
        system_prompt = system_prompt + digest
        n_rules = sum(1 for line in digest.splitlines() if line.startswith("- `"))
        n_domains = sum(1 for line in digest.splitlines() if line.startswith("### "))
        print(
            f"Corpus digest injected: {n_rules} existing rules across {n_domains} "
            "domains will be available for the model's coverage check."
        )

    urls = read_urls(urls_path)
    if args.limit is not None:
        urls = urls[: args.limit]

    processed_urls: set[str] = set() if args.force else load_processed_urls(output_path)
    if processed_urls:
        print(
            f"Skip-list: {len(processed_urls)} URL(s) already in {output_path.name} "
            "will be skipped (use --force to re-mine)."
        )

    client: Optional[anthropic.Anthropic] = None
    if urls and not args.dry_run:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            print("error: ANTHROPIC_API_KEY not set (use a .env file)", file=sys.stderr)
            return 1
        client = anthropic.Anthropic(api_key=api_key, max_retries=2)

    succeeded = 0
    skipped = 0
    already_processed = 0
    failed = 0
    rules_written = 0
    new_entry_ids: list[str] = []
    issues: list[dict] = []  # only failed/skipped URLs; success is derivable from entries_delta

    if not urls:
        print(f"no URLs to process in {urls_path} — regenerating library only")

    for entry in tqdm(urls, desc="sources"):
        if entry.startswith(TRANSCRIPT_PREFIX):
            ts_name = entry[len(TRANSCRIPT_PREFIX):].strip()
            if not ts_name:
                tqdm.write(f"[skip] {entry}: transcript filename is empty")
                issues.append({"key": entry, "status": "skipped", "reason": "transcript filename empty"})
                skipped += 1
                continue
            ts_result = read_transcript(transcripts_dir / ts_name)
            if ts_result is None:
                issues.append({"key": entry, "status": "skipped", "reason": "transcript read failed"})
                skipped += 1
                continue
            text, title, author, url = ts_result
            if url in processed_urls:
                tqdm.write(f"[done] {url}: already mined, skipping (use --force to re-mine)")
                already_processed += 1
                continue
        else:
            url = entry
            if url in processed_urls:
                tqdm.write(f"[done] {url}: already mined, skipping (use --force to re-mine)")
                already_processed += 1
                continue
            video_id = youtube_video_id(url)
            if video_id is not None:
                yt_result = fetch_youtube_article(url, video_id)
                if yt_result is None:
                    issues.append({"key": url, "status": "skipped", "reason": "no captions / transcript fetch failed"})
                    skipped += 1
                    continue
                text, title, author = yt_result
            else:
                html = fetch_url(url)
                if html is None:
                    issues.append({"key": url, "status": "skipped", "reason": "fetch failed (4xx or network)"})
                    skipped += 1
                    continue
                text, title, author = extract_article(html)

        if not text or len(text) < MIN_TEXT_LEN:
            chars = len(text) if text else 0
            tqdm.write(f"[skip] {url}: extracted text too short ({chars} chars)")
            error_logger.warning("short_or_empty_text url=%s len=%d", url, chars)
            issues.append({"key": url, "status": "skipped", "reason": f"text too short ({chars} chars)"})
            skipped += 1
            continue

        title_str = title or "(unknown)"
        user_message = (
            f"Article URL: {url}\n"
            f"Article Title: {title_str}\n\n"
            f"Article text:\n{text}"
        )

        if args.dry_run:
            tqdm.write(f"\n--- {url} ---")
            tqdm.write(f"title:  {title_str}")
            tqdm.write(f"author: {author or '(unknown)'}")
            tqdm.write(f"chars:  {len(text)}")
            tqdm.write(f"first 500 chars of user message:\n{user_message[:500]}")
            succeeded += 1
            continue

        assert client is not None
        try:
            response_text = call_anthropic(client, args.model, system_prompt, user_message)
        except Exception as e:
            tqdm.write(f"[fail] {url}: API error: {e}")
            error_logger.error("api_error url=%s error=%s", url, e)
            issues.append({"key": url, "status": "failed", "reason": f"API error: {e}"})
            failed += 1
            continue

        if not response_text:
            error_logger.error("empty_response url=%s", url)
            tqdm.write(f"[fail] {url}: empty response")
            issues.append({"key": url, "status": "failed", "reason": "empty response"})
            failed += 1
            continue

        if args.save_traces:
            trace_path = output_path.parent / "extraction_traces.jsonl"
            with open(trace_path, "a", encoding="utf-8") as tf:
                tf.write(
                    json.dumps(
                        {
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "url": url,
                            "model": args.model,
                            "response": response_text,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

        try:
            rules = json.loads(strip_code_fences(response_text))
        except json.JSONDecodeError as e:
            error_logger.error(
                "json_parse_error url=%s error=%s raw=%s", url, e, response_text[:2000]
            )
            tqdm.write(f"[fail] {url}: JSON parse error")
            issues.append({"key": url, "status": "failed", "reason": "JSON parse error"})
            failed += 1
            continue

        if not isinstance(rules, list):
            error_logger.error(
                "response_not_array url=%s type=%s", url, type(rules).__name__
            )
            tqdm.write(f"[fail] {url}: response was not a JSON array")
            issues.append({"key": url, "status": "failed", "reason": "response not a JSON array"})
            failed += 1
            continue

        extracted_at = datetime.now(timezone.utc).isoformat()
        valid_count = 0
        invalid_count = 0

        with open(output_path, "a", encoding="utf-8") as out:
            for rule in rules:
                rule_id = (
                    rule.get("rule", "<no rule field>")
                    if isinstance(rule, dict)
                    else "<not-an-object>"
                )
                err = validate_rule(rule)
                if err:
                    invalid_count += 1
                    tqdm.write(f"  dropped: {rule_id} - {err}")
                    error_logger.warning(
                        "invalid_rule url=%s rule_id=%s reason=%s rule=%s",
                        url,
                        rule_id,
                        err,
                        json.dumps(rule, default=str)[:1000],
                    )
                    continue
                if rule.get("severity") == "rule":
                    tqdm.write(
                        f"  note: severity=rule on {rule_id} - verify this is "
                        "an occasion-floor or body-rule context"
                    )
                rule["id"] = str(uuid.uuid4())
                rule["sources"] = [{
                    "url": url,
                    "title": title,
                    "author": author,
                    "extracted_at": extracted_at,
                }]
                out.write(json.dumps(rule, ensure_ascii=False) + "\n")
                new_entry_ids.append(rule["id"])
                valid_count += 1

        rules_written += valid_count
        succeeded += 1
        if valid_count > 0:
            processed_urls.add(url)
        else:
            reason = (
                f"{invalid_count} candidate(s) dropped at validation"
                if invalid_count > 0
                else "no candidates produced by model"
            )
            issues.append({"key": url, "status": "zero_rules", "reason": reason})
        tqdm.write(f"[ok] {url}: {valid_count} rules written, {invalid_count} dropped")

    print()
    print(f"Total URLs:        {len(urls)}")
    print(f"Succeeded:         {succeeded}")
    print(f"Already processed: {already_processed}")
    print(f"Skipped:           {skipped}")
    print(f"Failed:            {failed}")
    print(f"Rules written:     {rules_written}")
    if not args.dry_run:
        print(f"Output:            {output_path}")
        print(f"Errors log:        {error_log_path}")
        total_rules, total_sources = regenerate_library(output_path)
        print(
            f"Library:           {output_path.parent / 'library.md'} "
            f"({total_rules} rules across {total_sources} sources)"
        )
        print(f"Source index:      {output_path.parent / 'by_source.json'}")
        snapshot_dir = write_extract_snapshot(output_path, new_entry_ids, issues)
        if snapshot_dir is not None:
            print(f"Run snapshot:      {snapshot_dir}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
