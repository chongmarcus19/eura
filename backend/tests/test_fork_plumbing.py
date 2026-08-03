"""Coaching-fork plumbing — the load-bearing safety properties (board #381 commit 1).

Pure, no LLM/DB. The byte-identity property is THE safety property of the whole fork: flag off, or
verdict absent, must reproduce today's prompt exactly. These tests enumerate the guard registry
rather than spot-checking, and carry both safe cases (flag-on+verdict-absent, flag-off+verdict-
present) per CD's Q1-safety ruling.
"""

from __future__ import annotations

import inspect

import controller.eura_persona as ep
import prompts.eura_coaching_fork as ecf
import prompts.eura_coaching_system as ecs
from controller.session_state import CV_CONTEXT_MAX_AGE_SECONDS, SessionState

# A representative coaching context. build_coaching_prompt is defensive, so a thin dict renders a
# full prompt; the fork route only cares about the "verdict" key.
_BASE_CTX = {"transcript": "how does this look", "modality": "text"}
_VERDICT = {"artifact_id": "test", "verdict_block": {"verdict": {"judgment": "solid"}}}

# Distinctive head of the styling_knowledge section (slice 1's former drop target; un-stripped
# by board #444 decision 1 — the fork must render it again).
_STYLING_MARK = "STYLING KNOWLEDGE — ACTS ON IT"

# The founder COACHING RULES bundled inside styling_knowledge that B cannot supply (board #442 §1).
# Slice 1 stripped the whole section and took these with it; P0.1 restores them. Each entry is a
# verbatim fragment of the prod section, so a rewording in prod that is not mirrored into the fork
# breaks this test rather than silently dropping a protected rule.
_FOUNDER_COACHING_RULES = {
    "acts-not-explains": "STYLING KNOWLEDGE — ACTS ON IT, DOESN'T EXPLAIN IT",
    "teaching-is-opt-in": "Teaching mode is opt-in, never default.",
    "authority-calibration": "AUTHORITY CALIBRATION:",
    "confidence-tier-hedging": '"Probably faux at this price point" over "usually not real suede."',
    "confidence-tier-expert-vs-moving-target": "CONFIDENT WHERE YOU'RE THE EXPERT, A READ WHERE IT'S A MOVING TARGET:",
    "budget-match": "When recommending brands, always match the user's budget.",
    "accessories-first": "ACCESSORIES ARE THE FASTEST ELEVATION:",
    "accessory-before-swap": 'Default to "add one accessory" before "switch the top."',
    "elevation-over-validation": "ELEVATION OVER FLAT VALIDATION:",
    "footwear-range": "FOOTWEAR HAS RANGE — USE IT:",
    "underlayer-role": "UNDERLAYER MATCHES THE JACKET'S ROLE:",
    "voice-mode-camera-offer": "VAGUE DESCRIPTIONS → OFFER A LOOK:",
    "missing-item-bridge": "MISSING-ITEM BRIDGE (STRICT):",
}


def _sysprompt(ctx):
    return ep.get_system_prompt("rating", "text", coaching_context=ctx)


# --- Clone fidelity + drift ---------------------------------------------------------------


def test_clone_body_is_byte_copy_of_prod_modulo_fork_strip_lines():
    """The fork body is a byte-copy of prod EXCEPT the explicitly-marked `# FORK-STRIP` lines (the
    slice edits). Normalizing those out must reproduce prod's body exactly — so a prod change not
    mirrored, or ANY unmarked fork edit, breaks this. The marked lines are the only licensed drift."""
    prod_lines = (
        inspect.getsource(ecs.build_coaching_prompt).replace("def build_coaching_prompt(", "def X(", 1).splitlines()
    )
    fork_lines = [
        line
        for line in inspect.getsource(ecf.build_coaching_prompt_fork)
        .replace("def build_coaching_prompt_fork(", "def X(", 1)
        .splitlines()
        if "# FORK-STRIP" not in line
    ]
    assert prod_lines == fork_lines, "clone drifted from prod outside a # FORK-STRIP line (see FORK_DRIFT.md)"


def test_fork_renders_styling_knowledge_p0_1():
    """P0.1 (board #444 decision 1, Option A): slice 1 is REVERTED — the fork renders the whole
    styling_knowledge section again. The strip took founder coaching rules B cannot supply along
    with the B-duplicated mechanics; the mechanics-only split is P3.1."""
    fork = ecf.build_coaching_prompt_fork(dict(_BASE_CTX))
    assert _STYLING_MARK in fork
    assert "styling_knowledge" not in ecf.FORK_STRIPPED_SECTIONS


def test_founder_coaching_rules_are_byte_present_in_the_fork():
    """THE P0.1 acceptance test: every founder persona / phrasing / confidence-tier rule that renders
    in the prod prompt is byte-present in the fork prompt. This is the assertion that makes "the fork
    keeps Marcus's coaching rules" TRUE — it fails the moment a future slice strips one of them
    without an explicit replacement, and it is gated on prod so a prod reword breaks it here first."""
    prod = ecs.build_coaching_prompt(dict(_BASE_CTX))
    fork = ecf.build_coaching_prompt_fork(dict(_BASE_CTX))
    for label, fragment in _FOUNDER_COACHING_RULES.items():
        assert fragment in prod, f"{label!r} fragment no longer matches prod — update the test, not the fork"
        assert fragment in fork, f"founder coaching rule {label!r} is missing from the fork prompt"


def test_fork_prompt_differs_from_prod_ONLY_by_the_declared_rewrites():
    """Per board #438 the fork changes only the BRAIN; the coaching prompt, persona, phrasing and
    verbosity stay exactly prod. This used to assert byte-identity because no slice was active, and
    its docstring promised it would "fail loudly the moment a slice lands" — CLUSTER R COMMIT B is
    that slice, so the assertion is now the same property one level up: UNDO the declared rewrites
    and prod must come back exactly.

    That keeps the guarantee that matters (no UNDECLARED drift) while allowing the deliberate
    registry edit. A slice still cannot sneak in: anything not in FORK_REASON_REWRITES /
    FORK_STRIPPED_SECTIONS / FORK_POINTER_REWRITES fails here.
    """
    for ctx in (
        dict(_BASE_CTX),
        {**_BASE_CTX, "camera_active": True, "occasion": "date night", "weather": "58F"},
        {**_BASE_CTX, "modality": "voice", "current_state": "coaching_active"},
    ):
        fork = ecf.build_coaching_prompt_fork(dict(ctx))
        for old, new in ecf.FORK_REASON_REWRITES.items():
            fork = fork.replace(new, old)
        for old, new in ecf.FORK_POINTER_REWRITES.items():
            fork = fork.replace(new, old)
        assert fork == ecs.build_coaching_prompt(dict(ctx))


def test_every_declared_rewrite_actually_fires():
    """A rewrite whose anchor no longer matches prod's text is DEAD — it would silently stop applying
    while the registry still claims the slice is active. That is the worst failure mode available
    here, because the audit would read as done while the fork prompt reverted to prod's wording."""
    fork = ecf.build_coaching_prompt_fork(dict(_BASE_CTX))
    prod = ecs.build_coaching_prompt(dict(_BASE_CTX))
    for old, new in ecf.FORK_REASON_REWRITES.items():
        assert old in prod, f"anchor no longer present in prod, rewrite is dead: {old[:60]!r}"
        assert new in fork, f"replacement missing from the fork body: {new[:60]!r}"
        assert old not in fork, f"prod wording survived the rewrite: {old[:60]!r}"


def test_fork_keeps_all_non_stripped_sections():
    """Only the DECLARED strips differ — every non-stripped prod section still renders in the fork."""
    prod = ecs.build_coaching_prompt(dict(_BASE_CTX))
    fork = ecf.build_coaching_prompt_fork(dict(_BASE_CTX))
    for name in ecs._CORE_SECTIONS:
        if name in ecf.FORK_STRIPPED_SECTIONS:
            continue
        head = ecs._PROMPT_SECTIONS.get(name, "")[:60]
        if head and head in prod:  # gate on prod so templated sections don't false-negative
            assert head in fork, f"non-stripped section {name!r} vanished from the fork"


def test_pointer_is_intact_because_its_referent_is_back():
    """Board #370's standing rule (a strip can orphan a POINTER, not just a rule) cuts both ways: the
    rewrite existed ONLY because slice 1 removed the section reasoning_moments points at. With
    styling_knowledge restored the cross-ref resolves again, so the rewrite is retired — keeping it
    would be unmirrored divergence from prod. Any rewrite that returns with P3.1 must still be
    REFERENT-FREE (board #392 §2): the fork assembles identically on chat turns that inject no
    verdict content, so a rewrite pointing at 'the verdict' would orphan itself there."""
    fork = ecf.build_coaching_prompt_fork(dict(_BASE_CTX))
    assert ecf.FORK_POINTER_REWRITES == {}
    assert "(see STYLING KNOWLEDGE)" in fork  # pointer resolves — its section renders again
    assert _STYLING_MARK in fork
    assert "NOT teaching mode and NOT theory" in fork  # the reasoning_moments rule stays


# --- Guard registry / guard-drift --------------------------------------------------------


def test_guard_registry_names_resolve_to_real_constants():
    """Every guarded tail name must resolve to a real eura_persona constant, so a rename breaks THIS
    test instead of silently un-stripping a rule. Vacuous at commit 1 (empty registry); armed for
    slice 2, which adds _LAYERING_ADD / _WEATHER_LAYER_16_1_* / _OCCUPATION_CALIBRATION here."""
    for name in ecf.FORK_STRIPPED_TAILS:
        assert hasattr(ep, name), f"guarded tail {name!r} no longer exists on eura_persona (guard drift)"


# --- The byte-identity safety property (CD Q1-safety: both cases) -------------------------


def test_flag_off_verdict_present_is_byte_identical(monkeypatch):
    """CASE B: flag OFF + verdict PRESENT must equal today's prompt (verdict is inert until strips)."""
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    baseline = _sysprompt(dict(_BASE_CTX))
    with_verdict = _sysprompt({**_BASE_CTX, "verdict": _VERDICT})
    assert with_verdict == baseline


def test_flag_on_verdict_absent_is_byte_identical(monkeypatch):
    """CASE A: flag ON + verdict ABSENT must equal today's prompt (no verdict => full prompt)."""
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    baseline = _sysprompt(dict(_BASE_CTX))
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert _sysprompt(dict(_BASE_CTX)) == baseline


# --- Route predicate: fork engages ONLY on flag-on + verdict-present ----------------------


def _spy_fork(monkeypatch):
    calls = []
    real = ecf.build_coaching_prompt_fork

    def spy(ctx):
        calls.append(ctx)
        return real(ctx)

    monkeypatch.setattr("prompts.eura_coaching_fork.build_coaching_prompt_fork", spy)
    return calls


def test_fork_not_taken_flag_off_or_verdict_absent(monkeypatch):
    calls = _spy_fork(monkeypatch)
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    _sysprompt({**_BASE_CTX, "verdict": _VERDICT})  # flag off + verdict -> prod
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    _sysprompt(dict(_BASE_CTX))  # flag on + no verdict -> prod
    assert calls == [], "fork branch engaged on a path that must stay on prod"


def test_fork_taken_flag_on_and_verdict_present(monkeypatch):
    calls = _spy_fork(monkeypatch)
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    out = _sysprompt({**_BASE_CTX, "verdict": _VERDICT})
    assert len(calls) == 1, "fork branch did not engage on flag-on + verdict-present"
    # ROUTING is what this test owns. With slice 1 reverted the fork's OUTPUT equals prod's, so the
    # spy — not a prompt diff — is the evidence the branch was taken (board #444 decision 1).
    assert _STYLING_MARK in out
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    assert _STYLING_MARK in _sysprompt(dict(_BASE_CTX))  # the prod path keeps it too


def test_fork_active_predicate(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert ecf.fork_active({"verdict": _VERDICT}) is True
    assert ecf.fork_active({}) is False  # no verdict
    assert ecf.fork_active({"verdict": None}) is False  # never a partial; None => prod
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    assert ecf.fork_active({"verdict": _VERDICT}) is False  # flag off


# --- Verdict lifetime on SessionState ----------------------------------------------------


def test_verdict_is_session_lived_not_aged():
    """get_verdict has no freshness window (unlike get_fresh_cv_context). A verdict stamped 'long
    ago' still returns — the turn-5 boots case needs it after cv_context has aged to None."""
    from datetime import datetime, timedelta

    st = SessionState(user_id="u")
    st.set_verdict(_VERDICT)
    # Backdate well past the cv_context window; the verdict must still be present.
    st.verdict_timestamp = datetime.now() - timedelta(seconds=CV_CONTEXT_MAX_AGE_SECONDS * 10)
    assert st.get_verdict() == _VERDICT


def test_verdict_supersede_and_clear():
    st = SessionState(user_id="u")
    assert st.get_verdict() is None
    st.set_verdict(_VERDICT)
    assert st.get_verdict() == _VERDICT
    newer = {"artifact_id": "newer"}
    st.set_verdict(newer)  # a new camera read supersedes
    assert st.get_verdict() == newer
    st.set_verdict(None)  # explicit invalidation
    assert st.get_verdict() is None
    st.set_verdict(_VERDICT)
    st.clear_temporary_state()  # session timeout
    assert st.get_verdict() is None
    assert st.verdict_timestamp is None


# --- _build_coaching_context wiring (source-level; end-to-end needs a full controller) ----


def test_build_coaching_context_wires_verdict():
    from controller.mira_controller import MiraController

    src = inspect.getsource(MiraController._build_coaching_context)
    # Defensive access (getattr with a None default) so a legacy/mocked state without the method
    # can't crash context-building — but the verdict must still be wired in via get_verdict.
    assert '"verdict":' in src and "get_verdict" in src, "verdict wiring dropped from _build_coaching_context"


# --- Mutation prohibition: the fork must never touch prod's shared _PROMPT_SECTIONS (board #383 §2)


def test_fork_render_does_not_mutate_prod_prompt_sections():
    """_PROMPT_SECTIONS is a SHARED REFERENCE with prod. Rendering the fork must leave prod's dict
    byte-unchanged — key set AND every value. A slice that pop/del/setdefault's it (instead of a
    filtered copy) would corrupt prod's prompt process-wide; this catches it before it ships."""
    before_keys = set(ecs._PROMPT_SECTIONS.keys())
    before_values = dict(ecs._PROMPT_SECTIONS)
    ecf.build_coaching_prompt_fork({**_BASE_CTX, "verdict": _VERDICT})
    assert set(ecs._PROMPT_SECTIONS.keys()) == before_keys, "fork changed prod _PROMPT_SECTIONS key set"
    for k, v in before_values.items():
        assert ecs._PROMPT_SECTIONS[k] == v, f"fork mutated prod _PROMPT_SECTIONS[{k!r}]"


def test_stripped_sections_registry_names_resolve_to_real_sections():
    """The drop-key list is the enumerable registry (same pattern as the tails): every declared key
    must be a real prod section, so a prod rename breaks THIS test instead of silently un-stripping.
    Vacuous while the registry is empty (P0.1 reverted slice 1); armed for P3.1's mechanics-only
    split and any later whole-block strip."""
    for name in ecf.FORK_STRIPPED_SECTIONS:
        assert name in ecs._PROMPT_SECTIONS, f"declared drop-key {name!r} is not a real prod section"


def test_the_flag_rename_cannot_ship_as_an_outage(monkeypatch):
    """Board #505 renames the flag to EURA_REASONED_COACHING ("fork" describes a branch that is meant
    to disappear). But the OLD name is what is set on the Railway deploy TODAY, and this flag being on
    IS the product — so reading only the new name would have switched the reasoner off at the next
    deploy, with nothing failing loudly to explain it.

    Both names are honoured; the new one wins when both are set, so the old var can be deleted from
    Railway after the new one lands, in either order, with no window where coaching goes dark.
    """
    from prompts.eura_coaching_fork import coaching_fork_enabled

    monkeypatch.delenv("EURA_REASONED_COACHING", raising=False)
    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED", raising=False)
    assert coaching_fork_enabled() is False

    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")  # today's prod
    assert coaching_fork_enabled() is True

    monkeypatch.setenv("EURA_REASONED_COACHING", "1")  # both set, mid-migration
    assert coaching_fork_enabled() is True

    monkeypatch.setenv("EURA_REASONED_COACHING", "0")  # the new name is authoritative
    assert coaching_fork_enabled() is False

    monkeypatch.delenv("EURA_COACHING_FORK_ENABLED")  # old var deleted, new one alone
    monkeypatch.setenv("EURA_REASONED_COACHING", "1")
    assert coaching_fork_enabled() is True
