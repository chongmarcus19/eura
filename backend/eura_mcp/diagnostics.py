"""Read-only diagnostics extracted around a `process_user_request` turn.

Everything here reads existing state — no edits to `mira_controller.py`. Verified
reachable (see EURA_MCP_IMPLEMENTATION_PLAN.md §2 Gap A):
  - intent           -> controller._pipeline_metrics["intent"]   (set at :640)
  - knowledge_count  -> controller._pipeline_metrics["knowledge_entries"]
  - fsm state        -> controller.fsm.state (enum)
  - memory diff      -> load_tier1_memory() before vs after
"""

from __future__ import annotations

import contextlib
import datetime
import uuid
from typing import Any


def jsonable(value: Any) -> Any:
    """Coerce DB/enriched values (UUID, datetime, enum, RealDictRow) to JSON-safe."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    # enums (EuraState) and anything else -> their value or str
    inner = getattr(value, "value", None)
    if inner is not None and not callable(inner):
        return jsonable(inner)
    return str(value)


def fsm_state(controller) -> str | None:
    """Current FSM state as a string, or None if the FSM isn't initialized."""
    fsm = getattr(controller, "fsm", None)
    if fsm is None or getattr(fsm, "state", None) is None:
        return None
    return jsonable(fsm.state)


def pipeline_metrics(controller) -> dict:
    """Per-turn metrics the controller already collected this turn.

    `intent` is fully populated; `knowledge_entries` is a COUNT (not the list of
    which entries fired — see plan §4). Returns {} if the attribute is absent.
    """
    metrics = getattr(controller, "_pipeline_metrics", None)
    if not isinstance(metrics, dict):
        return {}
    return {
        "intent": metrics.get("intent"),
        "knowledge_count": metrics.get("knowledge_entries"),
        "enrichment_available": metrics.get("enrichment_available"),
        "enrichment_injected": metrics.get("enrichment_injected"),
    }


def reset_enrichment_routing() -> None:
    """Clear last-turn enrichment routing metrics before a turn, so a stale value
    from a prior turn can't be misread if this turn never fires enrichment."""
    try:
        from services.fashion import web_enrichment as we

        we.LAST_ENRICHMENT_METRICS.clear()
    except Exception:
        pass


def enrichment_routing() -> dict:
    """Last-turn web-enrichment routing signal, read-only from
    web_enrichment.LAST_ENRICHMENT_METRICS. `drop_reason` is the key field:
      None              -> enriched (or about to inject; see enrichment_injected)
      "flag_off"        -> EURA_WEB_ENRICHMENT_ENABLED / TAVILY_API_KEY gate closed
      "no_candidate"    -> no entity in the turn at all
      "curated_covered" -> entity present but the curated corpus already covers it
      "tavily_empty"    -> triggered, but Tavily returned nothing usable
      "tavily_exception"-> triggered, but the search call raised
    Empty dict if no enrichment ran in this process yet."""
    try:
        from services.fashion import web_enrichment as we

        m = we.LAST_ENRICHMENT_METRICS or {}
        return {
            "drop_reason": m.get("drop_reason"),
            "trigger_matched": m.get("trigger_matched"),
            "matched_entity": m.get("matched_entity"),
            "curated_covered": m.get("curated_covered"),
            "tavily_called": m.get("tavily_called"),
        }
    except Exception:
        return {}


# --------------------------------------------------------------------------- #
# Assembled-prompt capture (Round 4 Step 0 / 2a)                               #
# --------------------------------------------------------------------------- #
# Reads controller.eura_persona.LAST_PROMPT_CAPTURE — set on the coaching path of
# get_system_prompt() and read here within the same (serial) send_message turn,
# mirroring the LAST_ENRICHMENT_METRICS lifecycle. Pure substring detection on the
# fully assembled prompt; no controller edits, no behavior touched.

# The prior-session and episodic HEADERS are static template text — emitted on
# every coaching prompt regardless of whether memory exists (the block renders an
# empty sentinel when there's none). So a bare header match is True on any coaching
# turn and can't resolve the 1B fork. The presence bools below are therefore
# CONTENT-aware: header present AND the block is not its empty sentinel. The
# in-session block, by contrast, is conditionally appended (eura_persona.py:209),
# so its header IS an accurate content signal.
_PRIOR_SESSION_MARKER = "Recent sessions (most recent first):"  # eura_coaching_system.py:1081
_PRIOR_EMPTY_SENTINEL = "First session"  # eura_coaching_system.py:910/912 — empty prior-session block
_EPISODIC_MARKER = "Episodic recall (Tier 2):"  # eura_coaching_system.py:1083 (static header)
_EPISODIC_CONTENT_MARKER = "Matching recall(s):"  # eura_coaching_system.py:949 — populated Tier-2 only
_INSESSION_MARKER = "RECENT CONVERSATION (this session, oldest first"  # eura_persona.py:211 (conditional)
_SESSION_CONTEXT_MARKER = "SESSION CONTEXT"  # excerpt fallback anchor
_EXCERPT_WINDOW = 700  # per-window cap; two windows stay under the 1500 total
_BREVITY_ROOMY_MARKER = "2-3 sentences, 65 words maximum"  # eura_persona.py:137
_BREVITY_TIGHT_MARKER = "1-2 sentences, 35 words maximum"  # eura_persona.py:136

# Pass 5A-tail markers (eura_persona.py) — verify the tail activation reminders
# actually reached the model on this turn. PHRASE/DEFAULT are always-on (the
# delivery signal); TASTE is gated on a taste anchor, so its absence alone is not
# a delivery failure. Headers, not full blocks — substring match is sufficient.
_PASS_5A2_TAIL_MARKER = "PHRASE SUPPRESSION (STRICT)"  # eura_persona.py _PHRASE_SUPPRESSION_TAIL
_PASS_5A3_TAIL_MARKER = "DEFAULT-OUTFIT DIVERSITY (STRICT)"  # eura_persona.py _DEFAULT_DIVERSITY_TAIL
_PASS_5A1_TAIL_MARKER = "TASTE-DIFFERENTIATED COACHING:"  # eura_persona.py _TASTE_ACTIVATION_TAIL


def _has_prior_session(prompt: str) -> bool:
    """True iff the prior-session block rendered real content — header present AND
    the block is not the static 'First session' empty sentinel."""
    idx = prompt.find(_PRIOR_SESSION_MARKER)
    if idx == -1:
        return False
    seg = prompt[idx + len(_PRIOR_SESSION_MARKER) :].lstrip()
    return not seg.startswith(_PRIOR_EMPTY_SENTINEL)


def reset_prompt_capture() -> None:
    """Clear last-turn assembled-prompt capture before a turn, so a stale prompt
    can't be misread if this turn never reaches the coaching path (mirrors
    reset_enrichment_routing)."""
    try:
        import controller.eura_persona as ep

        ep.LAST_PROMPT_CAPTURE = None
    except Exception:
        pass


def _excerpt_window(prompt: str, marker: str, size: int = _EXCERPT_WINDOW) -> str | None:
    """A ≤size-char window anchored on `marker`, or None if the marker is absent.
    Ellipsis-suffixed when it runs past `size`."""
    idx = prompt.find(marker)
    if idx == -1:
        return None
    window = prompt[idx : idx + size]
    if idx + size < len(prompt):
        window += "…"
    return window


def _user_msg_signals() -> dict:
    """The last coaching call's USER message, reduced to presence flags plus an excerpt.

    Read from persona_client.LAST_CALL_CAPTURE rather than threaded through, for the same reason
    LAST_PROMPT_CAPTURE is a module global: nothing on the live path reads it. Flags rather than the
    whole message because the user message carries the full structured read on a follow-up turn and
    would swamp a per-turn diagnostic block; the excerpt is there for a human to eyeball.
    """
    out = {
        "user_msg_captured": False,
        "user_msg_has_followup_rule": False,
        "user_msg_has_choose_rule": False,
        "user_msg_has_lead_rule": False,
        "user_msg_excerpt": None,
    }
    try:
        import services.llm.persona_client as pc

        call = pc.LAST_CALL_CAPTURE
        if not isinstance(call, dict):
            return out
        msg = call.get("prompt") or ""
        if not msg:
            return out
        out["user_msg_captured"] = True
        out["user_msg_has_followup_rule"] = "this is a FOLLOW-UP, not a new read" in msg
        out["user_msg_has_choose_rule"] = "HOW TO USE THE READ ABOVE — this part is YOURS" in msg
        out["user_msg_has_lead_rule"] = "WHAT THIS TURN IS ABOUT" in msg
        out["user_msg_excerpt"] = msg[:1500] + "…" if len(msg) > 1500 else msg
    except Exception:
        pass  # a diagnostic must never break the turn it is describing
    return out


def prompt_snapshot() -> dict:
    """Read-only snapshot of the last assembled coaching prompt (Step 0 + Step 2a).

    `prompt_captured` is the sentinel: False means the coaching path never ran this
    turn, so the other fields are 'not applicable', not 'absent'. The presence bools
    substring-match section headers in the assembled prompt; `prompt_memory_excerpt`
    is the human backstop — two ~700-char windows (prior-session + in-session) so it
    covers BOTH memory blocks even when the prior-session block is missing.

    Step 2a (brevity routing): `brevity_directive` is "roomy"/"tight"/None read off
    the prompt tail; `_primary_intent` and `_prior_substantive_turn` are the exact
    values _brevity_directive consumed (captured alongside the prompt — no recompute).
    `prompt_captured=True` + `brevity_directive=None` = coaching ran and correctly
    omitted the directive (text mode or non-substantive intent).

    `prompt_has_prior_session` / `prompt_has_episodic_recall` are CONTENT-aware: the
    headers are static template text (always present on a coaching prompt), so these
    detect rendered content, not the bare header — otherwise both would read True on
    every coaching turn and the 1B fork wouldn't resolve."""
    default = {
        "prompt_captured": False,
        "prompt_has_prior_session": False,
        "prompt_has_episodic_recall": False,
        "prompt_has_insession_history": False,
        "prompt_has_memory_fewshot": False,
        "prompt_has_coverage_hedge": False,
        "prompt_has_5a_tail": False,
        "prompt_5a_tail": {"phrase_suppression": False, "default_diversity": False, "taste_activation": False},
        "prompt_tail_excerpt": None,
        "prompt_memory_excerpt": None,
        "brevity_directive": None,
        "_primary_intent": None,
        "_prior_substantive_turn": None,
        # Reasoned-turn arm (board #3). Without these the harness can see the prompt but not
        # whether the reasoned SECTION rendered, which is the thing a Phase 1/2 failure has to be
        # attributed to. verdict_active is the section gate; disposition and the frame hash say
        # which read it was gating on.
        "verdict_active": False,
        "verdict_disposition": None,
        "verdict_frame_hash": None,
        "prompt_has_opinion_hold": False,
        # The USER message of the last coaching call. FOLLOW_UP_RULE / CHOOSE_RULE / LEAD_RULE are
        # injected there, not into the system prompt, and they outrank every system-prompt tail —
        # so a run that reads only the system prompt is blind to what most constrained the reply.
        "user_msg_captured": False,
        "user_msg_has_followup_rule": False,
        "user_msg_has_choose_rule": False,
        "user_msg_has_lead_rule": False,
        "user_msg_excerpt": None,
    }
    try:
        import controller.eura_persona as ep

        cap = ep.LAST_PROMPT_CAPTURE
        if not isinstance(cap, dict):
            return default
        prompt = cap.get("prompt") or ""

        prior_win = _excerpt_window(prompt, _PRIOR_SESSION_MARKER) or _excerpt_window(prompt, _SESSION_CONTEXT_MARKER)
        insession_win = _excerpt_window(prompt, _INSESSION_MARKER)
        windows = [w for w in (prior_win, insession_win) if w]
        if windows:
            excerpt = "\n…\n".join(windows)
        elif len(prompt) > _EXCERPT_WINDOW:
            excerpt = prompt[:_EXCERPT_WINDOW] + "…"
        else:
            excerpt = prompt
        if len(excerpt) > 1500:  # defense-in-depth; two windows already stay under
            excerpt = excerpt[:1500] + "…"

        if _BREVITY_TIGHT_MARKER in prompt:
            brevity = "tight"
        elif _BREVITY_ROOMY_MARKER in prompt:
            brevity = "roomy"
        else:
            brevity = None

        # Round 4 Step 1B — did the memory-usage few-shot actually append this turn?
        # The sentinel is owned by eura_persona (single source of truth); reference
        # it off the already-imported module so a reworded block can't desync this
        # check. True/False here is the verification-validity backstop: it lets a
        # 1B fixture distinguish "fix present, model still misused memory" from
        # "gate misfired, block absent" (and surfaces a misnamed gate key as
        # always-False across fixtures).
        memory_fewshot = ep._MEMORY_FEWSHOT_SENTINEL in prompt

        # Round 4 Step 5 — did the signal-based coverage-gap hedge append this turn?
        # Sentinel owned by eura_persona (single source of truth). Lets a fixture
        # distinguish "hedge present, model still leaked" from "gate misfired, hedge
        # absent" on a coverage_gap turn.
        coverage_hedge = ep._COVERAGE_GAP_SENTINEL in prompt

        # Pass 5A-tail — did the tail activation reminders reach the model this turn?
        # has_5a_tail is the delivery signal: the two always-on blocks present. The
        # gated taste_activation is reported separately (its absence on an anchorless
        # user is correct, not a failure). prompt_tail_excerpt is the last ~600 chars
        # (what Haiku sees last) so a human can eyeball the true tail ordering.
        tail_5a = {
            "phrase_suppression": _PASS_5A2_TAIL_MARKER in prompt,
            "default_diversity": _PASS_5A3_TAIL_MARKER in prompt,
            "taste_activation": _PASS_5A1_TAIL_MARKER in prompt,
        }
        has_5a_tail = tail_5a["phrase_suppression"] and tail_5a["default_diversity"]
        tail_excerpt = (prompt[-600:] if len(prompt) > 600 else prompt) or None

        return {
            "prompt_captured": True,
            "prompt_has_prior_session": _has_prior_session(prompt),
            "prompt_has_episodic_recall": _EPISODIC_CONTENT_MARKER in prompt,
            "prompt_has_insession_history": _INSESSION_MARKER in prompt,
            "prompt_has_memory_fewshot": memory_fewshot,
            "prompt_has_coverage_hedge": coverage_hedge,
            "prompt_has_5a_tail": has_5a_tail,
            "prompt_5a_tail": tail_5a,
            "prompt_tail_excerpt": tail_excerpt,
            "prompt_memory_excerpt": excerpt or None,
            "brevity_directive": brevity,
            "_primary_intent": cap.get("primary_intent"),
            "_prior_substantive_turn": cap.get("prior_substantive_turn"),
            "verdict_active": bool(cap.get("verdict_active")),
            "verdict_disposition": cap.get("disposition"),
            "verdict_frame_hash": cap.get("verdict_frame_hash"),
            # Pass 22 — did the opinion hold reach the model this turn? Injection-side, so a fixture
            # can tell "she was told and ignored it" from "the gate never fired", the same way
            # memory_fewshot and coverage_hedge do for their blocks.
            "prompt_has_opinion_hold": bool(cap.get("opinion_hold")),
            **_user_msg_signals(),
        }
    except Exception:
        return default


def known_facts_diff(before: dict | None, after: dict | None) -> dict:
    """Keys whose value changed in users.known_facts across the turn."""
    before = (before or {}).get("known_facts") or {}
    after = (after or {}).get("known_facts") or {}
    changed: dict[str, Any] = {}
    for key in set(before) | set(after):
        if before.get(key) != after.get(key):
            changed[key] = {"from": jsonable(before.get(key)), "to": jsonable(after.get(key))}
    return changed


def session_count_delta(before: dict | None, after: dict | None) -> int:
    """How many distilled sessions appeared this turn (memory-write signal)."""
    b = len((before or {}).get("recent_sessions") or [])
    a = len((after or {}).get("recent_sessions") or [])
    return a - b


# --------------------------------------------------------------------------- #
# knowledge_fired capture + knowledge on/off toggle (B1)                       #
# --------------------------------------------------------------------------- #
# Both are PER-TURN context managers that patch attributes of
# prompts.eura_coaching_system (`ecs`) and fully restore at their own boundary,
# so nothing leaks into the next turn. Used nested: knowledge_disabled OUTER,
# knowledge_capture INNER — capture then wraps whatever select_knowledge is at
# that point (the disable-stub on a disabled turn, the real selector otherwise),
# so `cap.fired == []` on a disabled turn and the next ON turn is unaffected.
# stdio MCP is serial; the single-flight guard below is defense-in-depth.


def _entry_summary(e):
    if not isinstance(e, dict):
        return {"value": str(e)}
    return {"type": e.get("type"), "domain": e.get("domain"), "rule": e.get("rule")}


class _KnowledgeCapture:
    """Holds the entries select_knowledge returned this turn. `fired` is None
    until select_knowledge runs, then a list (possibly empty)."""

    def __init__(self):
        self.fired = None


@contextlib.contextmanager
def knowledge_capture():
    """Per-turn wrap of eura_coaching_system.select_knowledge to record which
    entries fired. Wraps whatever the attribute currently is and restores it on
    exit — no residue, re-arms every turn. Read `cap.fired` while/after the
    block (the cap object outlives it); do NOT add a drain-style take_*, which
    would read [] after the wrapper is removed."""
    import prompts.eura_coaching_system as ecs

    cap = _KnowledgeCapture()
    orig = ecs.select_knowledge

    def wrapper(*args, **kwargs):
        result = orig(*args, **kwargs)
        try:
            cap.fired = [_entry_summary(e) for e in (result or [])]
        except Exception:
            cap.fired = None
        return result

    ecs.select_knowledge = wrapper
    try:
        yield cap
    finally:
        ecs.select_knowledge = orig


_VALID_DISABLE_MODES = ("selector", "selector+brand")
_toggle_active = False


@contextlib.contextmanager
def knowledge_disabled(mode: str):
    """Per-turn knowledge-layer disable for the A/B on/off diff. Modes:
      "off"            -> no patching (yield immediately)
      "selector"       -> select_knowledge -> [] AND apply_celebrity_framework_floor
                          -> pass-through (fold the celebrity floor into selector-off
                          so a "dress like X" turn can't re-inject the generic
                          framework and contaminate the off-arm)
      "selector+brand" -> the above PLUS get_brand_graph().detect_brands_in_text() -> []
    Patches module attrs of eura_coaching_system (the module-level get_brand_graph
    REF, NOT the live singleton) and restores in finally. Raises on re-entry while
    a toggle is active — stdio MCP is serial; this guards a future concurrent
    caller from cross-contaminating the on/off arms."""
    global _toggle_active
    if mode not in _VALID_DISABLE_MODES:
        yield  # "off" / unknown -> coerced to no-op, no patching path taken
        return
    if _toggle_active:
        raise RuntimeError(
            "knowledge_disabled re-entered while a toggle is active — send_message "
            "must be single-flight for a trustworthy on/off diff"
        )

    import prompts.eura_coaching_system as ecs

    _toggle_active = True
    orig_select = ecs.select_knowledge
    orig_floor = ecs.apply_celebrity_framework_floor
    orig_get_brand_graph = ecs.get_brand_graph

    def _stub_select(*args, **kwargs):
        return []

    def _passthrough_floor(context, selected, *args, **kwargs):
        return selected

    ecs.select_knowledge = _stub_select
    ecs.apply_celebrity_framework_floor = _passthrough_floor

    if mode == "selector+brand":

        class _EmptyBrandGraph:
            def detect_brands_in_text(self, *args, **kwargs):
                return []

        _empty_bg = _EmptyBrandGraph()

        def _stub_get_brand_graph(*args, **kwargs):
            return _empty_bg

        ecs.get_brand_graph = _stub_get_brand_graph

    try:
        yield
    finally:
        ecs.select_knowledge = orig_select
        ecs.apply_celebrity_framework_floor = orig_floor
        ecs.get_brand_graph = orig_get_brand_graph
        _toggle_active = False
