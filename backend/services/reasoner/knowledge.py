"""Scoped, self-diagnosing knowledge firing (REDLINE 3 + DESIGN_LOG DECISION 14).

Knowledge fires into BOTH B and C, scoped differently:
  - Phase B (verdict) pulls MECHANICS-scoped entries (proportion/color/fit/layering/occasion +
    the physical fabric/footwear reads) and is TASTE-BLIND — no taste_identity in the scoring
    context, so no taste boosting occurs. That is the diet enforced at the selector.
  - Phase C (fit) pulls TASTE-relative + BRAND-graph entries, with taste_identity in context.

The live selector (`select_knowledge`) returns entries but DROPS the score. The frozen schema
needs `knowledge_fired: [{slug, score, phase_scope}]` plus `knowledge_considered` and
`min_score_applied` so a bare empty list becomes self-diagnosing ("40 considered, top 0.06,
floor 0.4, nothing cleared" — the analyze_outfit zero-fire investigation, instrumented). So we
reuse `select_knowledge` for the WHICH-fired decision (it carries the real gates) and re-score
the selected entries to recover the score.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from services.fashion.knowledge_selector import (
    _allowed_actionability_levels,
    _allowed_coaching_surfaces,
    _corpus_idf,
    _derive_coaching_moment,
    _extract_keywords,
    _score_entry,
    _user_taste_directions,
    resolve_occasion,
    select_knowledge,
)
from services.fashion.knowledge_store import get_entries

from .config import (
    B_MECHANICS_DOMAINS,
    C_TASTE_BRAND_DOMAINS,
    KNOWLEDGE_MIN_RELEVANCE,
)
from .schema import KnowledgeFired

logger = logging.getLogger(__name__)


@dataclass
class KnowledgeResult:
    """What one scoped knowledge fire yields: the persisted signal + the prompt rendering."""

    fired: list[KnowledgeFired]
    considered: int
    min_score_applied: float
    prompt_text: str  # compact rendering of the fired entries, for injection into the phase prompt


def _render_for_prompt(entries: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for e in entries:
        rule = str(e.get("rule", "?"))
        guidance = str(e.get("guidance") or e.get("principle") or e.get("summary") or "").strip()
        if len(guidance) > 400:
            guidance = guidance[:400].rstrip() + "…"
        lines.append(f"- {rule}: {guidance}" if guidance else f"- {rule}")
    return "\n".join(lines)


def _scope_for_entry(phase: str, entry: dict[str, Any]) -> str:
    if phase == "verdict":
        return "mechanics"
    # Phase C: brand_positioning is the brand-graph scope; everything else is taste-relative.
    return "brand" if entry.get("domain") == "brand_positioning" else "taste"


def _score(entry: dict[str, Any], ctx: dict[str, Any], candidates: list[dict[str, Any]]) -> float:
    """Recover the scalar relevance score for one already-selected entry.

    Resolves the occasion through the SAME helper `select_knowledge` used, against the
    same candidate list. It has to: an occasion this scoped corpus cannot match is
    softened to None during selection, and re-scoring here with the raw value would put
    the occasion hard gate back in front of an entry that had already been selected —
    reporting 0.0 for every entry fired on such a turn.
    """
    coaching_moment = ctx.get("coaching_moment") or _derive_coaching_moment(ctx)
    occasion, _oov = resolve_occasion(ctx.get("occasion"), candidates)
    _n, idf_map = _corpus_idf(candidates)
    val = _score_entry(
        entry=entry,
        transcript_keywords=_extract_keywords(ctx.get("transcript", "")),
        allowed_act=_allowed_actionability_levels(coaching_moment),
        allowed_surfaces=_allowed_coaching_surfaces(ctx.get("current_state")),
        coaching_moment=coaching_moment,
        occasion=occasion,
        # taste directions only present for C; empty for B (diet enforced at the selector).
        user_taste_directions=_user_taste_directions(ctx.get("taste_identity")),
        current_state=ctx.get("current_state"),
        idf_map=idf_map,
    )
    return round(float(val), 4)


def fire_knowledge(
    context: dict[str, Any],
    *,
    phase: str,
    min_relevance: float = KNOWLEDGE_MIN_RELEVANCE,
    max_entries: int = 3,
) -> KnowledgeResult:
    """Fire scoped knowledge for a phase.

    phase == "verdict" -> mechanics domains, taste-blind context.
    phase == "fit"     -> taste + brand domains, taste-bearing context.

    `considered` = how many in-scope entries the selector scored; `fired` = those that cleared the
    floor (capped), each with its score + scope. Never raises — knowledge never sinks the artifact.
    """
    domains = B_MECHANICS_DOMAINS if phase == "verdict" else C_TASTE_BRAND_DOMAINS
    try:
        candidates = [e for e in get_entries() if e.get("domain") in domains]
        considered = len(candidates)
        if not candidates:
            return KnowledgeResult([], 0, min_relevance, "")
        selected = select_knowledge(
            context,
            entries=candidates,
            max_entries=max_entries,
            min_relevance=min_relevance,
        )
        fired = [
            KnowledgeFired(
                slug=str(e.get("rule", "?")),
                score=_score(e, context, candidates),
                phase_scope=_scope_for_entry(phase, e),
            )
            for e in selected
        ]
        return KnowledgeResult(fired, considered, min_relevance, _render_for_prompt(selected))
    except Exception:
        logger.exception("reasoner.knowledge fire_knowledge failed (phase=%s)", phase)
        return KnowledgeResult([], 0, min_relevance, "")
