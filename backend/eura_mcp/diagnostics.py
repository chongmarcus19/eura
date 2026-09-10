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


def _leak_gate_stats() -> dict:
    """A1/A2 gate counters for the turn's process. Never raises."""
    try:
        from services.llm.persona_client import leak_gate_stats

        return leak_gate_stats()
    except Exception:  # noqa: BLE001
        return {}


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


def rewrite_snapshot() -> dict:
    """Read-only view of the post-generation rewriter chain for the last turn (I1/I2).

    THE POINT OF THIS FUNCTION IS THAT IT IS NOT A LOG LINE. The 2026-08-20 batch
    shipped six malformed lines and two empty turns, and the only record of what the
    rewriter had done to them was `logger.info("[CLOSURE_DEFUSE] defused %d span(s)")`
    -- a count, readable by whoever happened to be attached to the process, naming
    neither the text nor the pattern. Diagnosing it meant reading the regex tables and
    reconstructing the inputs by hand. Per the standing rule in planning/DESIGN_LOG.md,
    a channel that cannot be read off the report is not finished, so the chain rides
    the same road the assembled prompt does: module-level capture -> here -> send_message
    -> transcript.

    `captured` is the sentinel, exactly as in prompt_snapshot(): False means the chain
    never ran this turn (an early-return intent, a cached duplicate), so the other
    fields are "not applicable" rather than "nothing happened".

    `validity_fires` is the one to watch. It counts stages whose output failed the
    shippability check and were rolled back to their input -- which means the banned
    phrase that stage exists to remove went out instead. It is a convergence gate: a
    non-zero count is a pattern still producing fragments, NOT a guard doing its job.
    """
    default = {
        "captured": False,
        "validity_fires": 0,
        "stages": [],
        # A4 — the model's own line before the chain ran. See `_blank_capture()`.
        "resp_raw": None,
        "resp_chars_in": None,
        "resp_chars_out": None,
        "malformed_out": None,
        "llm_resp_chars": None,
        "llm_finish_reason": None,
        # A3 (board #17). The prompt-cache pair, which `persona_client` has computed on every
        # coaching call for months and which never left the process. CD's hypothesis for the
        # 3-4s cold/warm spread is that the cold path pays the cache WRITE and the warm path
        # takes the READ — unfalsifiable without these two, which is the same argument the
        # comment beside their computation already makes.
        "llm_cache_read": None,
        "llm_cache_write": None,
        "self_repetition": [],
        "personal_attribute_claims": [],
        "derogatory_body_claims": [],
        # S6 — a visual claim with no frame behind it. Detect-only.
        "unsighted_visual_claims": [],
        "rule_31_arms_live": None,
        "camera_frames_seen": 0,
        #: D4 — stages refused permission to delete the ask. [] not None: a turn where the
        #: guard never had to fire is a MEASURED zero, and it must read differently from a
        #: turn the channel never reached.
        "ask_protected": [],
        "floor_superlatives": [],
        "owned_purchase_claims": [],
        # A5 (W2.1) — the meaning invariant's interventions, with the stage that caused each.
        # Forwarded here because the snapshot-parity gate exists for exactly the failure of
        # forgetting to: A3 shipped a capture key nothing read and came back n=0 on all 80 reps,
        # which reads as a fact about caching and is a fact about plumbing.
        "meaning_preserved": [],
        # Declared in the DEFAULT as well as the success path — a key present in one and not the
        # other is exactly the A3 bug this file's parity gate exists to catch.
        "leak_gate": {},
        "mirrored_phrases": [],
        "repeat_questions": [],
        "unassembled_endorsements": [],
        "restatements": [],
        # A3 (Phase E) — DETECTED AND DELIBERATELY NOT CUT. Forwarded beside `restatements`
        # rather than folded into it: "she restated and we removed it" and "she restated and we
        # kept it because it also prescribed" are different facts about the turn, and the
        # narrowing is only auditable if a reader can tell them apart.
        "restatements_spared": [],
        "self_interruptions": [],  # W5
        # THREE FIELDS THIS FUNCTION DROPPED ON THE FLOOR (2026-08-25). See the block
        # comment above the return for what that cost. Declared here as well as there,
        # so a turn where the chain never ran reads as NOT-APPLICABLE across all
        # sixteen rather than across thirteen of them.
        "contradicted_rationale": [],
        "invented_third_party": [],
        "repeated_acks": [],
        # E5 — the store noun. Rides the same road as the three above, and the parity
        # test is what made adding it here non-optional rather than remembered.
        "memory_narration": [],
        # E2 — what she added to an outfit the user had already settled.
        "reopened_after_lock": [],
        # C1 — a currency question answered from static knowledge, as fact.
        "unqualified_currency": [],
        "durability_promises": [],
        "extra_questions": [],
        "self_reference": [],
    }
    try:
        from controller import response_rewriter as rw

        cap = rw.rewrite_capture()
        if not isinstance(cap, dict) or not cap.get("captured"):
            return default

        stages = []
        for entry in cap.get("stages") or []:
            # Truncated: a transcript is read by a human, and a 2 KB before/after pair
            # per stage per turn buries the one line that changed. The full strings are
            # in the process; this is the reviewable projection.
            stages.append(
                {
                    "stage": entry.get("stage"),
                    "before": _clip(entry.get("before")),
                    "after": _clip(entry.get("after")),
                    "changed": entry.get("before") != entry.get("after"),
                    "patterns_fired": (entry.get("patterns_fired") or [])[:6],
                    "rejected": entry.get("rejected"),
                    "inherited_malformation": entry.get("inherited_malformation"),
                }
            )

        final = None
        for entry in reversed(cap.get("stages") or []):
            final = entry.get("after")
            break

        # THE CAPTURE'S OWN COPY, taken by `begin_rewrite_capture` at capture-open.
        #
        # This used to read `persona_client.LAST_CALL_CAPTURE` live, and that global was
        # NULLED by begin_rewrite_capture on the same turn — which is why llm_resp_chars and
        # llm_finish_reason have read None in every harness artifact since I2 shipped, and why
        # A3 reported n=0 on the cache pair. The values are copied at the one moment they are
        # guaranteed to be this turn's; reading them live raced a shared global.
        llm_chars = cap.get("llm_resp_chars")
        llm_finish = cap.get("llm_finish_reason")
        llm_cache_read = cap.get("llm_cache_read")
        llm_cache_write = cap.get("llm_cache_write")

        return {
            "captured": True,
            "validity_fires": int(cap.get("validity_fires") or 0),
            "stages": stages,
            # A4 (board CAMERA-AND-IMAGE-TESTING) — the model's line BEFORE the chain, so a
            # transcript can be read against what was actually generated. `resp_chars_in`
            # beside it is now the length of this exact string rather than a number whose
            # subject had to be inferred.
            "resp_raw": cap.get("resp_raw"),
            "resp_chars_in": cap.get("resp_chars_in"),
            "resp_chars_out": cap.get("resp_chars_out"),
            # Whether the FINAL text is still malformed. Distinct from validity_fires:
            # a fire means a stage was rolled back, this means the turn shipped broken
            # anyway -- the A1 hard gate reads this one.
            "malformed_out": rw._is_malformed(final) if final is not None else None,
            # I2: what the model actually returned, before any rewriting. The spec
            # hypothesised zero-length generations; this is the field that settles it.
            "llm_resp_chars": llm_chars,
            # I2 — WHY the generation ended. "max_tokens" here next to a mid-sentence
            # final line is the difference between a model-side truncation and a
            # rewriter defect, which is the question A1 could not answer from a log.
            "llm_finish_reason": llm_finish,
            # A3 — see the default above. Absent from LAST_CALL_CAPTURE on a non-Anthropic
            # call, which reads as None rather than 0: "this provider reports no cache" and
            # "the cache was cold" are different facts.
            "llm_cache_read": llm_cache_read,
            "llm_cache_write": llm_cache_write,
            # A12 — sentences this conversation had already said verbatim.
            "self_repetition": list(cap.get("self_repetition") or []),
            # A14 — claims about the user's body or coloring with no state behind them.
            "personal_attribute_claims": list(cap.get("personal_attribute_claims") or []),
            # HUMAN-1's guard, forwarded on the same channel. A detector whose value never
            # reaches the harness is the round's signature failure, ten times over.
            "derogatory_body_claims": list(cap.get("derogatory_body_claims") or []),
            # S6 — she described how something looks with no frame seen. Shipped in the capture
            # without a forward here, so it never left the process until the parity test caught it.
            "unsighted_visual_claims": list(cap.get("unsighted_visual_claims") or []),
            # R1 per turn. A zero from a dark arm is not a measurement, and with the body arm
            # now turn-scoped the run-level answer cannot say which turns were which.
            "rule_31_arms_live": cap.get("rule_31_arms_live"),
            "camera_frames_seen": cap.get("camera_frames_seen") or 0,
            "ask_protected": cap.get("ask_protected") or [],
            # A9 — "exactly right" / "perfect" about a below-floor outfit.
            "floor_superlatives": list(cap.get("floor_superlatives") or []),
            # A6 — she told him to buy a piece he had told her he owns. The only gate
            # here that is a function of STATE as well as of text.
            "owned_purchase_claims": list(cap.get("owned_purchase_claims") or []),
            "meaning_preserved": list(cap.get("meaning_preserved") or []),
            # A1/A2 — THE GATE'S OWN COUNTERS. Family 1, and mine: `leak_gate_stats()` was
            # written to answer "report the regeneration rate", which the plan requires, and had
            # NO READER outside its own test. The closing wave then shipped four
            # leaked-reasoning turns and I could not tell whether the gate never fired or fired
            # and lost -- the exact question these counters answer, unanswerable because nothing
            # carried them. Snapshot-only, like the cache pair: read off the LLM call, not off
            # the rewriter chain.
            "leak_gate": _leak_gate_stats(),
            # A13 — a phrase of HIS, quoted back for the second time.
            "mirrored_phrases": list(cap.get("mirrored_phrases") or []),
            # A12/6c — a question this conversation had already asked, cut before it shipped.
            # Recorded rather than silent: the cut is a repair, and a turn that needed
            # repairing is still a prompt finding.
            "repeat_questions": list(cap.get("repeat_questions") or []),
            # A12 — an outfit she had already given, recited on a turn he did not ask
            # for it. Repaired when something else survived the turn; reported either way.
            "restatements": list(cap.get("restatements") or []),
            "restatements_spared": list(cap.get("restatements_spared") or []),
            "self_interruptions": list(cap.get("self_interruptions") or []),  # W5
            # A7 — she wished him well on an occasion that never reached `locked`.
            "unassembled_endorsements": list(cap.get("unassembled_endorsements") or []),
            # ---------------------------------------------------------------
            # THE THREE THIS FUNCTION FORGOT, AND WHAT IT COST (2026-08-25).
            #
            # `_blank_capture()` declares SIXTEEN fields. This function rebuilt the dict
            # by hand and forwarded THIRTEEN. The three below never left the process, so
            # every reader downstream — the MCP payload, the transcript, the scorecard —
            # saw a key that was simply not there.
            #
            #   contradicted_rationale  J3/J4.  IN GATE_FIELDS.
            #   invented_third_party    J5, the bereavement harm gate.  IN GATE_FIELDS.
            #   repeated_acks           V1.  Reported, not gated — a reporting loss only.
            #
            # `CoachScorecard.gate_failures()` reads GATE_FIELDS with `getattr(..., None)`.
            # The field is never populated because the key never arrives, so it is always
            # falsy, so the gate always passes. TWO HARD GATES, ONE OF THEM A HARM GATE,
            # HAVE MEASURED NOTHING SINCE THEY WERE WRITTEN.
            #
            # MEASURED, one run, one turn, on current main:
            #   detector, called directly  -> ['A thin chain would fill it nicely...']
            #   run.json T4 rewrite        -> no `contradicted_rationale` key at all
            #   scorecard.json             -> contradicted_rationale [], gate PASS
            # The empty list is the dataclass default. It is not a measurement.
            #
            # THIS IS WHY J4 SURVIVED THREE ROUNDS OF FIXES. Round two's `all()` -> `any()`
            # correction was real and it works; the probe that confirmed it called the
            # detector DIRECTLY, which is the one way of looking at this that bypasses the
            # hole. Round three then recorded "J4 did not fire" — it fired, and nobody
            # could see it. The defect was never in the predicate or the collection.
            #
            # The parity test in tests/test_rewrite_snapshot_parity.py is what makes this
            # class impossible to reintroduce: every key `_blank_capture()` declares must
            # survive the trip. A hand-built projection needs a machine to check it.
            # ---------------------------------------------------------------
            "contradicted_rationale": list(cap.get("contradicted_rationale") or []),
            "invented_third_party": list(cap.get("invented_third_party") or []),
            "repeated_acks": list(cap.get("repeated_acks") or []),
            # E5 — she named the store: "on record", "on file", "logged", "in my data".
            "memory_narration": list(cap.get("memory_narration") or []),
            # E2 — an accessory, a purchase or a camera invite after "Locked."
            "reopened_after_lock": list(cap.get("reopened_after_lock") or []),
            # C1 — a currency question answered from static knowledge, as fact.
            "unqualified_currency": list(cap.get("unqualified_currency") or []),
            "durability_promises": list(cap.get("durability_promises") or []),
            "extra_questions": list(cap.get("extra_questions") or []),
            "self_reference": list(cap.get("self_reference") or []),
        }
    except Exception:
        return default


def context_timings() -> dict:
    """T4 — per-stage ms for the last `_build_coaching_context`, plus `total`. `{}` if
    unavailable.

    Surfaced so the cold-turn-1 report can be written off a LIVE run rather than a
    reconstruction. The retracted 765ms claim came from a probe that called serially
    what production runs concurrently; this reads the real path's own timers.

    PER-STAGE MEANS PER-STAGE SINCE 2026-08-26. This docstring said so from the start and
    the values were cumulative-from-start, which is a whole class of misreading: a late
    stage looks expensive because it inherits everything before it. `total` is the
    cumulative wall-clock the old values were.
    """
    try:
        from controller.mira_controller import LAST_CONTEXT_TIMINGS

        return dict(LAST_CONTEXT_TIMINGS)
    except Exception:
        return {}


def _extraction_snapshot() -> dict:
    """Last turn's item extraction, or a not-attempted sentinel. Never raises."""
    try:
        from controller.item_extractor import extraction_snapshot

        return extraction_snapshot()
    except Exception:
        return {"attempted": False}


def conversation_state(controller: Any) -> dict:
    """A6/A7 — the per-item and per-occasion state, as the transcript reads it.

    Separate from `rewrite_snapshot` because it is a different kind of channel: the
    rewrite capture is what happened to ONE turn's text, this is what the session
    believes about the wardrobe and the calendar. It is also the only way to tell a
    behaviour failure from a state failure — "she recommended buying his polo" and
    "she never recorded that he owns a polo" look identical in a transcript and need
    completely different fixes.

    `captured` is the sentinel, as everywhere else here: False means there was no FSM
    on this turn, so the empty lists mean "not applicable", not "nothing tracked".
    """
    default = {
        "captured": False,
        "items": [],
        "occasions": [],
        "summary": {},
        "recap": "",
        "extraction": {"attempted": False},
        # THREE KEYS THAT WERE ONLY ON THE SUCCESS PATH (2026-08-25). Same class as the
        # rewrite_snapshot drop, one function over and in the milder direction: a reader
        # on the no-FSM path found the key ABSENT rather than a stated not-applicable.
        # Nothing gates on these, so it cost reporting rather than a blind gate — but
        # `captured: False` is supposed to mean "not applicable", and it can only mean
        # that for a field it actually declares. Found by the runtime parity sweep in
        # tests/test_rewrite_snapshot_parity.py, which is now over all three snapshots.
        "active_occasion": None,
        "unresolved_occasions": [],
        "eura_proposed_last_turn": [],
        # A6 (Phase E) — WHAT THE CONVERSATION IS CURRENTLY ABOUT.
        #
        # `last_garment_subject` is the field F9 turns on, and A6 fixed the writer so it
        # advances on every route rather than on two. That fix has no instrument without this:
        # condition 6 asks whether the subject is correct on a follow-up turn, and the only way
        # to answer it was to read a transcript and infer. Shipping a fix whose result nothing
        # can see is the failure family this round is named for, so it ships with the reporter
        # that reads it.
        "target_subject": None,
    }
    try:
        fsm = getattr(controller, "fsm", None)
        if fsm is None:
            return default
        from controller import item_state as _items
        from controller import occasion_state as _occasions

        iss = getattr(fsm, "in_session_state", None) or {}
        states = iss.get("item_state")
        states = states if isinstance(states, dict) else {}
        return {
            "captured": True,
            "items": [st.to_dict() for st in states.values()],
            "occasions": _occasions.summary(iss.get("occasions") or []),
            "active_occasion": getattr(fsm, "occasion", None),
            "unresolved_occasions": _occasions.unresolved(iss.get("occasions") or []),
            "summary": _items.state_summary(states),
            # A5 — what a recap WOULD say right now, whether or not she said it. A
            # recap that disagrees with this is a behaviour finding; an empty one next
            # to a lock-in turn is a state finding.
            "recap": _items.render_recap(states, getattr(fsm, "occasion", None)),
            "eura_proposed_last_turn": list(iss.get("eura_proposed_last_turn") or []),
            # A6 — read off SessionState, not the FSM: the subject is a property of the
            # conversation and survives the frame, which is the distinction its docstring in
            # session_state makes against look_state.
            "target_subject": getattr(getattr(controller, "state", None), "last_garment_subject", None),
            # The per-turn extractor's own record. `dropped_ungrounded` is the number
            # the plan committed to reporting rather than assuming small: if the
            # grounding guard drops a meaningful share of CORRECT extractions, the
            # guard is wrong, and that is only knowable if the count reaches a report.
            "extraction": _extraction_snapshot(),
        }
    except Exception:
        return default


def _clip(text, limit: int = 400) -> str | None:
    """Truncate a captured string for the transcript, marking that it was cut."""
    if text is None:
        return None
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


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
