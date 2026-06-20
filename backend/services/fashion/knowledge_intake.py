"""Knowledge-rule intake (board #103.4, step B) — Eura sourcing mart fit rules,
the knowledge-layer mirror of the brand intake pipeline.

Claude-as-2026-stylist PROPOSES mart-actionable fit/silhouette rules; Eura VETS them
against the existing corpus, the canonical category vocab, the locked cut vocabulary,
and the gender scopes; the keepers stage into knowledge_staging.jsonl; knowledge_merge
lands them in entries.jsonl; open_knowledge_pr carries that to a human-reviewed PR.
Same shape as brand intake (propose_brands -> vet -> stage -> merge -> open PR), and
"Eura proposes, humans dispose" all the way through.

TWO things make this different from a bare query-hint generator:
  1. Every proposed rule is a FULL DUAL-PURPOSE entry — `guidance` (so the coaching
     layer loads it) AND a `mart_rule` block (so the mart acts on it). The board-#88
     "one source, multiple consumers" goal, enforced at the source so no rule is born
     mart-only.
  2. FRONTIER model (claude-sonnet-4-6 via model_router 'knowledge_rule_sourcing'),
     not gpt-4o-mini — structured stylist judgment is the coaching instruction-following
     class, where the cheap models hit a ceiling.

The LLM call is injectable (`completer`) so every caller unit-tests offline. This module
is READ-ONLY over entries.jsonl; only knowledge_merge appends there, and only via a PR.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from services.fashion.brand_graph_schema import CANONICAL_CATEGORIES, canonical_category
from services.fashion.fit_vocab import CUTS, GENDER_SCOPES, is_cut, is_gender_scope
from services.mart.harness.mart_rules import _coerce_rule, load_rules

logger = logging.getLogger(__name__)

# An async completer: prompt -> raw model text. Default routes to the frontier model.
Completer = Callable[[str], Awaitable[str]]

_SOURCING_TASK = "knowledge_rule_sourcing"  # claude-sonnet-4-6 via model_router
_DATA = Path(__file__).parent / "data"
_STAGING = _DATA / "knowledge_staging.jsonl"
_ENTRIES = _DATA / "entries.jsonl"

_RECOMMENDATIONS = ("add", "watch", "reject")


async def _default_completer(prompt: str) -> str:
    """Route the prompt through the frontier sourcing model (Anthropic SDK directly —
    model_router's get_client is OpenAI-only, so we mirror persona_client's path)."""
    from anthropic import AsyncAnthropic

    from services.llm.model_router import get_model_for_task

    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise ValueError("Missing ANTHROPIC_API_KEY for knowledge_rule_sourcing")
    client = AsyncAnthropic(api_key=api_key, timeout=60.0)
    resp = await client.messages.create(
        model=get_model_for_task(_SOURCING_TASK),
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    parts = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
    return "".join(parts)


# --- JSON parsing (tolerant of fences / leading prose) --------------------------


def _strip_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t.split("\n", 1)[-1] if "\n" in t else t
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    return t.strip()


def parse_json_array(content: str) -> list[dict[str, Any]]:
    """Parse a JSON array of rule objects from model text. Returns [] on failure."""
    t = _strip_fence(content)
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", t, re.DOTALL)
        if not m:
            logger.warning("knowledge intake: no JSON array in model output")
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        data = data.get("rules") or data.get("candidates") or [data]
    return [d for d in data if isinstance(d, dict)]


def _slugify(name: str) -> str:
    return re.sub(r"[\s-]+", "_", (name or "").strip().lower()).strip("_")


# --- Generation -----------------------------------------------------------------


def _existing_rule_ids() -> set[str]:
    """Rule ids already in the corpus (entries.jsonl) — to avoid proposing dups."""
    ids: set[str] = set()
    if _ENTRIES.exists():
        for line in _ENTRIES.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ids.add(str(json.loads(line).get("rule", "")).strip().lower())
            except json.JSONDecodeError:
                continue
    return {i for i in ids if i}


def build_rule_generation_prompt(focus: str, count: int = 8, *, existing_ids: set[str] | None = None) -> str:
    """The prompt that makes the frontier model emit exact-schema mart fit rules — each
    a FULL dual-purpose entry (guidance + mart_rule), constrained to the canonical
    category slugs, the locked cut vocab, and the gender scopes, avoiding existing ids."""
    existing = sorted(existing_ids if existing_ids is not None else _existing_rule_ids())
    cats = ", ".join(sorted(CANONICAL_CATEGORIES))
    cuts = ", ".join(sorted(CUTS))
    scopes = ", ".join(sorted(GENDER_SCOPES))
    avoid = ", ".join(existing[:200]) if existing else "(none loaded)"
    return (
        f"You are a working 2026 menswear/womenswear stylist encoding your fit and silhouette "
        f"judgment into rules a shopping engine can ACT on. Focus: {focus}.\n\n"
        f"Propose {count} fit/silhouette rules. Output ONLY a JSON array; each element is one "
        "rule object with EXACTLY these fields:\n"
        '  "type": "directive"\n'
        '  "domain": "fit"\n'
        '  "rule": lowercase_snake_case unique id (e.g. "mens_jeans_default_straight_not_skinny")\n'
        '  "gender": one of [' + scopes + "]\n"
        '  "guidance": the coaching directive — what Eura should ADVISE in conversation, '
        "opinionated and conditional (when it applies, the exception). This is REQUIRED so the "
        "coaching layer loads the rule, not just the mart.\n"
        '  "insight": the underlying stylist reasoning in one or two sentences\n'
        '  "eura_voice": how Eura SAYS it out loud, in her own grounded voice\n'
        '  "surfaces_when": [keyword phrases that should trigger this in coaching]\n'
        '  "confidence": "high" | "medium" | "low"\n'
        '  "mart_rule": {\n'
        f'      "applies_to": {{"categories": [subset of: {cats}], "gender_scope": one of [{scopes}]}},\n'
        f'      "fit_default": the cut to PREFER, one of [{cuts}],\n'
        '      "query_hint": the words to fold into a product search (e.g. "straight fit"),\n'
        '      "exclude_terms": [dated cut words to drop from results, e.g. "skinny", "slim"]\n'
        "  }\n\n"
        "RULES:\n"
        f"- categories MUST come from the canonical list above; fit_default + any cut you name MUST be "
        f"from [{cuts}]; gender + gender_scope MUST be from [{scopes}].\n"
        "- gender_scope is MANDATORY and load-bearing: a men's-default fit rule must NOT apply to women "
        "(women's denim keeps the full fit range in 2026). Scope honestly.\n"
        "- Encode a real CURRENT (2026) take, not a generic timeless fact — the value is shaping what the "
        "user SEES, so be specific and opinionated.\n"
        "- guidance AND mart_rule are both required on every rule.\n"
        f"- Do NOT propose a rule whose id duplicates an existing one: {avoid}\n"
    )


async def generate_rules(focus: str, count: int = 8, *, completer: Completer | None = None) -> list[dict[str, Any]]:
    """Eura proposes `count` mart fit-rule candidates for a focus area (exact schema)."""
    prompt = build_rule_generation_prompt(focus, count)
    raw = await (completer or _default_completer)(prompt)
    return parse_json_array(raw)


# --- Structural vetting (NEW / DUP / INVALID) -----------------------------------


def review_rule_candidate(candidate: dict[str, Any], *, existing_ids: set[str] | None = None) -> dict[str, Any]:
    """Validate one rule candidate against the corpus + vocabs. INVALID if it can't
    join the system (missing guidance/mart_rule, non-canonical category, bad cut/scope);
    DUP if its rule id is already in entries.jsonl; else NEW."""
    existing = existing_ids if existing_ids is not None else _existing_rule_ids()
    errors: list[str] = []
    warnings: list[str] = []

    rule_id = str(candidate.get("rule") or "").strip()
    if not rule_id:
        errors.append("missing `rule` id")

    entry_type = candidate.get("type", "directive")
    content_field = "guidance" if entry_type == "directive" else "insight"
    if not str(candidate.get(content_field) or "").strip():
        errors.append(f"missing `{content_field}` (the coaching layer would skip this entry)")

    block = candidate.get("mart_rule")
    if not isinstance(block, dict):
        errors.append("missing `mart_rule` block")
    else:
        applies = block.get("applies_to") or {}
        raw_cats = applies.get("categories") or []
        if not raw_cats:
            errors.append("mart_rule.applies_to.categories is empty")
        unmapped = [c for c in raw_cats if canonical_category(str(c)) is None]
        if unmapped:
            errors.append(f"non-canonical categories: {unmapped}")
        scope = str(applies.get("gender_scope") or "").strip().lower()
        if not is_gender_scope(scope):
            errors.append(f"gender_scope {scope!r} not in {sorted(GENDER_SCOPES)}")
        fit_default = block.get("fit_default")
        if fit_default is not None and not is_cut(str(fit_default)):
            errors.append(f"fit_default {fit_default!r} not in the cut vocab {sorted(CUTS)}")
        if not str(block.get("query_hint") or "").strip() and not block.get("exclude_terms"):
            warnings.append("mart_rule has neither query_hint nor exclude_terms — it won't shape anything")
        # final gate: does it coerce the same way the live consumer reads it?
        if not errors and _coerce_rule(candidate, staged=True) is None:
            errors.append("mart_rule does not coerce (the mart would ignore it)")

    if not is_gender_scope(str(candidate.get("gender") or "").strip().lower()):
        warnings.append(f"top-level gender {candidate.get('gender')!r} not a known scope")

    status = "INVALID" if errors else ("DUP" if rule_id.lower() in existing else "NEW")
    return {
        "status": status,
        "rule": rule_id,
        "gender": candidate.get("gender"),
        "errors": errors,
        "warnings": warnings,
        "candidate": candidate,
    }


def review_rule_batch(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate + dedup a whole rule batch. Acceptable = status NEW, no errors."""
    existing = _existing_rule_ids()
    rows = [review_rule_candidate(c, existing_ids=existing) for c in candidates if isinstance(c, dict)]
    summary = {
        "total": len(rows),
        "new": sum(1 for r in rows if r["status"] == "NEW"),
        "dup": sum(1 for r in rows if r["status"] == "DUP"),
        "invalid": sum(1 for r in rows if r["status"] == "INVALID"),
    }
    return {"summary": summary, "rows": rows}


# --- Eura's editorial judgment + deterministic contradiction check --------------

_JUDGE_PROMPT = (
    "You are Eura, a taste-first stylist deciding whether a proposed fit rule belongs in your "
    "curated knowledge corpus. The rule will deterministically shape what products a user sees, "
    "so it must be a genuine, current (2026) take — not a generic platitude, not already-dated.\n\n"
    "Proposed rule:\n{summary}\n\n"
    "Judge it honestly and skeptically. Return ONLY a JSON object:\n"
    '  "sound": true|false  (a real, current, defensible stylist take — not generic, not dated)\n'
    '  "worth_adding": true|false  (specific and opinionated enough to actually shape a feed)\n'
    f'  "recommendation": one of {list(_RECOMMENDATIONS)}\n'
    '  "eura_take": YOUR genuine one-line opinion on this rule in your own voice\n'
    '  "reason": one line justifying the recommendation\n'
    '  "confidence": "high"|"medium"|"low"\n\n'
    "RULE: 'add' = a sound, specific take worth encoding; 'watch' = real but weak/too-generic to act on; "
    "'reject' = wrong, dated, or contradicts how menswear/womenswear actually reads in 2026."
)


def _rule_summary(c: dict[str, Any]) -> str:
    mr = c.get("mart_rule") or {}
    applies = mr.get("applies_to") or {}
    return (
        f"id={c.get('rule', '?')} | gender={c.get('gender', '?')}\n"
        f"guidance: {c.get('guidance', '')}\n"
        f"categories={applies.get('categories', [])} scope={applies.get('gender_scope', '?')} "
        f"fit_default={mr.get('fit_default', '?')} query_hint={mr.get('query_hint', '?')!r} "
        f"exclude={mr.get('exclude_terms', [])}"
    )


def find_contradictions(candidate: dict[str, Any]) -> list[str]:
    """Deterministic check: does this rule's fit_default conflict with an EXISTING rule
    on the same (category, gender)? Eura vetting against the corpus, mechanically — a
    men's-denim->relaxed proposal contradicts a live men's-denim->straight rule."""
    rule = _coerce_rule(candidate, staged=True)
    if rule is None or rule.fit_default is None:
        return []
    hits: list[str] = []
    for existing in load_rules():
        if existing.rule_id == rule.rule_id:
            continue
        if existing.fit_default is None or existing.fit_default == rule.fit_default:
            continue
        if existing.gender_scope != rule.gender_scope and "unisex" not in (existing.gender_scope, rule.gender_scope):
            continue
        shared = existing.categories & rule.categories
        if shared:
            hits.append(
                f"{sorted(shared)} {rule.gender_scope}: proposes {rule.fit_default}, "
                f"but {existing.rule_id} already says {existing.fit_default}"
            )
    return hits


def _safe_obj(content: str) -> dict[str, Any]:
    """Parse a single JSON object from model text (tolerant of fences/prose)."""
    t = _strip_fence(content)
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        obj = json.loads(m.group(0)) if m else {}
    return obj if isinstance(obj, dict) else {}


def _normalize_judgment(j: dict[str, Any]) -> dict[str, Any]:
    rec = str(j.get("recommendation", "")).strip().lower()
    return {
        "sound": bool(j.get("sound", False)),
        "worth_adding": bool(j.get("worth_adding", False)),
        "recommendation": rec if rec in _RECOMMENDATIONS else "watch",
        "eura_take": str(j.get("eura_take", "")),
        "reason": str(j.get("reason", "")),
        "confidence": str(j.get("confidence", "")).strip().lower() or "low",
    }


async def judge_rule(candidate: dict[str, Any], *, completer: Completer | None = None) -> dict[str, Any]:
    """Eura's editorial judgment on one rule (sound / worth_adding / recommendation +
    her own take) PLUS a deterministic contradiction check against the live corpus. A
    real contradiction forces recommendation -> reject (a feed can't carry two opposite
    fit defaults for the same cell) and is reported for the human to resolve."""
    raw = await (completer or _default_completer)(_JUDGE_PROMPT.format(summary=_rule_summary(candidate)))
    judgment = _normalize_judgment(_safe_obj(raw))
    contradictions = find_contradictions(candidate)
    if contradictions:
        judgment["contradicts"] = contradictions
        judgment["recommendation"] = "reject"
        judgment["sound"] = False
        if not judgment["reason"]:
            judgment["reason"] = "contradicts an existing rule on the same category+gender"
    return judgment


_MAX_CONCURRENCY = 5


async def _attach_judgment(report: dict[str, Any], completer: Completer | None) -> dict[str, Any]:
    """Judge the NEW rows in parallel (bounded). One bad rule is logged + skipped."""
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)
    new_rows = [r for r in report.get("rows", []) if r.get("status") == "NEW"]

    async def _judge_one(r: dict[str, Any]) -> None:
        async with sem:
            try:
                r["judgment"] = await judge_rule(r["candidate"], completer=completer)
            except Exception as e:
                logger.warning(f"judge_rule failed for {r.get('rule')!r}: {e}")
                r["judgment"] = {}

    await asyncio.gather(*(_judge_one(r) for r in new_rows))
    return report


async def propose_and_vet(
    focus: str, count: int = 8, *, completer: Completer | None = None, with_judgment: bool = True
) -> dict[str, Any]:
    """Generate a rule batch for a focus, vet it structurally, then judge the NEW ones
    (sound / worth_adding / recommendation + contradiction check)."""
    candidates = await generate_rules(focus, count, completer=completer)
    report = review_rule_batch(candidates)
    report["focus"] = focus
    if with_judgment:
        await _attach_judgment(report, completer)
    return report


# --- Staging --------------------------------------------------------------------

_REVIEW_BLOCK_KEYS = (
    "type",
    "domain",
    "rule",
    "gender",
    "guidance",
    "insight",
    "eura_voice",
    "surfaces_when",
    "confidence",
    "mart_rule",
)


def to_staging_record(candidate: dict[str, Any], *, judgment: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize an accepted candidate into a staging record: the corpus-shaped entry
    plus a `_review` block (status staged, blank approved_by) carrying Eura's take —
    exactly the shape knowledge_merge reads and strips. Mirrors brand to_staging_record."""
    rec = {k: candidate[k] for k in _REVIEW_BLOCK_KEYS if candidate.get(k) not in (None, "", [])}
    rec.setdefault("rule", _slugify(str(candidate.get("rule", ""))))
    rec["_review"] = {
        "status": "staged",
        "source": "eura_sourced",
        "approved_by": None,
        "eura_take": (judgment or {}).get("eura_take", ""),
        "recommendation": (judgment or {}).get("recommendation", ""),
        "notes": (judgment or {}).get("reason", ""),
    }
    return rec


def stage_rules(report: dict[str, Any], *, staging_path: str | Path | None = None, add_only: bool = True) -> list[str]:
    """Append the keeper rules from a vet report to knowledge_staging.jsonl (the
    transient intake buffer knowledge_merge reads). add_only keeps just the 'add'
    recommendations; set False to stage every NEW row. Returns the staged rule ids."""
    path = Path(staging_path) if staging_path is not None else _STAGING
    staged: list[str] = []
    lines: list[str] = []
    for r in report.get("rows", []):
        if r.get("status") != "NEW":
            continue
        j = r.get("judgment") or {}
        if add_only and j.get("recommendation") != "add":
            continue
        rec = to_staging_record(r["candidate"], judgment=j)
        lines.append(json.dumps(rec, ensure_ascii=False))
        staged.append(rec["rule"])
    if lines:
        with path.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return staged
