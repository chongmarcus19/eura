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
    "fit",
}

VALID_SEVERITIES = {"rule", "strong_preference", "suggestion", "context_dependent"}

VALID_CONFIDENCE = {"medium", "high"}

LLM_REQUIRED_FIELDS = frozenset({
    "domain",
    "rule",
    "guidance",
    "reasoning",
    "conditions",
    "exceptions",
    "severity",
    "eura_voice",
    "anti_chatgpt",
    "source_aesthetic",
    "confidence",
})

_REQUIRED_NONEMPTY_STRINGS = (
    "rule",
    "guidance",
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
DEFAULT_OUTPUT = "output/entries.jsonl"
DEFAULT_PROMPT = "prompts/rule_extraction.txt"
ERROR_LOG_NAME = "extraction_errors.log"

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
    client: anthropic.Anthropic, model: str, system_prompt: str, user_message: str
) -> str:
    """Call the Messages API with retry on rate-limit / transient errors."""
    backoff = 2.0
    last_err: Optional[Exception] = None
    for attempt in range(1, API_MAX_RETRIES + 1):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_OUTPUT_TOKENS,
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
    (e.g., model invents new fields) surfaces immediately."""
    if not isinstance(rule, dict):
        return "rule is not an object"

    keys = set(rule.keys())
    missing = LLM_REQUIRED_FIELDS - keys
    if missing:
        return f"missing required field(s): {sorted(missing)}"
    extras = keys - LLM_REQUIRED_FIELDS
    if extras:
        return f"unexpected extra field(s): {sorted(extras)}"

    for field in _REQUIRED_NONEMPTY_STRINGS:
        value = rule[field]
        if not isinstance(value, str) or not value.strip():
            return f"field {field!r} must be a non-empty string"

    if rule["domain"] not in VALID_DOMAINS:
        return f"invalid domain: {rule['domain']!r}"
    if rule["severity"] not in VALID_SEVERITIES:
        return f"invalid severity: {rule['severity']!r}"
    if rule["confidence"] not in VALID_CONFIDENCE:
        return f"invalid confidence: {rule['confidence']!r}"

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

    exceptions = rule["exceptions"]
    if not isinstance(exceptions, list) or not exceptions:
        return "exceptions must be a non-empty array"
    for v in exceptions:
        if not isinstance(v, str) or not v.strip():
            return "exceptions contains a non-string or empty value"
        if v.strip().lower() in _BANNED_EXCEPTION_VALUES:
            return f"exceptions contains banned sentinel value {v!r}"

    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mine fashion articles into structured JSON rules."
    )
    parser.add_argument("--urls", default=DEFAULT_URLS, help="input file of URLs (one per line)")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="output JSONL file")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="system prompt file")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Anthropic model id")
    parser.add_argument("--limit", type=int, default=None, help="process at most N URLs")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="fetch and clean articles, print what would be sent, don't call API",
    )
    parser.add_argument(
        "--save-traces",
        action="store_true",
        help="write each model response (preamble + JSON) to "
        "<output-dir>/extraction_traces.jsonl for calibration review",
    )
    args = parser.parse_args()

    load_dotenv()

    urls_path = Path(args.urls)
    output_path = Path(args.output)
    prompt_path = Path(args.prompt)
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

    urls = read_urls(urls_path)
    if args.limit is not None:
        urls = urls[: args.limit]

    if not urls:
        print(f"no URLs to process in {urls_path}")
        return 0

    client: Optional[anthropic.Anthropic] = None
    if not args.dry_run:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            print("error: ANTHROPIC_API_KEY not set (use a .env file)", file=sys.stderr)
            return 1
        client = anthropic.Anthropic(api_key=api_key, max_retries=2)

    succeeded = 0
    skipped = 0
    failed = 0
    rules_written = 0

    for url in tqdm(urls, desc="articles"):
        video_id = youtube_video_id(url)
        if video_id is not None:
            yt_result = fetch_youtube_article(url, video_id)
            if yt_result is None:
                skipped += 1
                continue
            text, title, author = yt_result
        else:
            html = fetch_url(url)
            if html is None:
                skipped += 1
                continue
            text, title, author = extract_article(html)

        if not text or len(text) < MIN_TEXT_LEN:
            chars = len(text) if text else 0
            tqdm.write(f"[skip] {url}: extracted text too short ({chars} chars)")
            error_logger.warning("short_or_empty_text url=%s len=%d", url, chars)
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
            failed += 1
            continue

        if not response_text:
            error_logger.error("empty_response url=%s", url)
            tqdm.write(f"[fail] {url}: empty response")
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
            failed += 1
            continue

        if not isinstance(rules, list):
            error_logger.error(
                "response_not_array url=%s type=%s", url, type(rules).__name__
            )
            tqdm.write(f"[fail] {url}: response was not a JSON array")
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
                if rule["severity"] == "rule":
                    tqdm.write(
                        f"  note: severity=rule on {rule_id} - verify this is "
                        "an occasion-floor or body-rule context"
                    )
                rule["id"] = str(uuid.uuid4())
                rule["source"] = {
                    "url": url,
                    "title": title,
                    "author": author,
                    "extracted_at": extracted_at,
                }
                out.write(json.dumps(rule, ensure_ascii=False) + "\n")
                valid_count += 1

        rules_written += valid_count
        succeeded += 1
        tqdm.write(f"[ok] {url}: {valid_count} rules written, {invalid_count} dropped")

    print()
    print(f"Total URLs:    {len(urls)}")
    print(f"Succeeded:     {succeeded}")
    print(f"Skipped:       {skipped}")
    print(f"Failed:        {failed}")
    print(f"Rules written: {rules_written}")
    if not args.dry_run:
        print(f"Output:        {output_path}")
        print(f"Errors log:    {error_log_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
