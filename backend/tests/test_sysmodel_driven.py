"""Tests for the driven collector's privacy guards and the generator's assembly.

These do NOT drive a real arc — that costs LLM calls and hits the production
database. They test the two things that must hold before an arc is ever run:
the user-namespace guard, and the allowlist that decides what a captured turn is
allowed to contain.

The allowlist is the load-bearing one. Local dev points at the production
database, so a captured run CAN see real content; the only reason it cannot end
up in a shared HTML page is that the capture is built by allowlist rather than
scrubbed by denylist. A denylist would be one new diagnostics key away from
leaking, and the leak would be silent.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from services.sysmodel import collect_driven, conviction_probe, findings, render, topology
from services.sysmodel.collect_static import collect

BACKEND = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Namespace guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["marcus", "test_someone_else", "", "sysmodel_arc", "prod_user"])
def test_guard_rejects_anything_outside_the_sysmodel_namespace(bad):
    with pytest.raises(ValueError, match="test_sysmodel_"):
        collect_driven._guard(bad)


def test_guard_accepts_the_namespace():
    assert collect_driven._guard("test_sysmodel_arc") == "test_sysmodel_arc"


# ---------------------------------------------------------------------------
# The allowlist
# ---------------------------------------------------------------------------


def _hostile_turn() -> dict:
    """A diagnostics dict stuffed with everything that must not survive capture."""
    return {
        "intent": "fashion_question",
        "latency_ms": 1234,
        "knowledge_count": 3,
        "knowledge_fired": ["entry about wide-leg trousers", "entry about loafers"],
        "prompt_captured": True,
        "prompt_has_prior_session": True,
        # --- none of the following may appear in the capture ---
        "response": "You should wear the navy overshirt with the straight-leg jeans.",
        "prompt_tail_excerpt": "…RESPONSE LENGTH (this turn, strict)…",
        "prompt_memory_excerpt": "Recent sessions: user said he hates skinny jeans",
        "transcript": "i can't stand anything too baggy",
        "user_text": "my name is Jordan and I live in Leeds",
        "some_future_diagnostics_key": "a key that did not exist when this was written",
        "build_loop": {
            "named_specific": True,
            "asked_gap": False,
            "capability_leak": ["mentions_closet"],
            "proposed_items": ["navy overshirt", "straight-leg jeans"],
            "in_play": "burgundy pants",
        },
        "state_diff": {
            "fsm": {"from": "idle", "to": "coaching_clothing"},
            "sessions_added": 0,
            "known_facts_changed": {
                "dislikes_constraints": ["baggy tops"],
                "identity": {"name": "Jordan"},
            },
        },
        "enrichment_routing": {
            "tavily_called": True,
            "drop_reason": "tavily_empty",
            "matched_entity": "Aime Leon Dore",
        },
    }


def test_capture_keeps_only_allowlisted_structure():
    out = collect_driven._capture_turn(_hostile_turn())
    assert out["intent"] == "fashion_question"
    assert out["latency_ms"] == 1234
    assert out["prompt_has_prior_session"] is True
    assert out["fsm"] == {"from": "idle", "to": "coaching_clothing"}


def test_capture_drops_free_text_fields_entirely():
    out = collect_driven._capture_turn(_hostile_turn())
    for banned in (
        "response",
        "prompt_tail_excerpt",
        "prompt_memory_excerpt",
        "transcript",
        "user_text",
        "some_future_diagnostics_key",
    ):
        assert banned not in out, f"{banned} survived the allowlist"


def test_capture_drops_unlisted_keys_inside_allowlisted_blocks():
    """A block being allowlisted must not allowlist everything inside it.

    `build_loop.proposed_items` is garment text Eura generated for this user;
    `in_play` is the seeded scenario. Neither is on the block's key list.
    """
    out = collect_driven._capture_turn(_hostile_turn())
    assert "proposed_items" not in out["build_loop"]
    assert "in_play" not in out["build_loop"]
    assert out["build_loop"]["named_specific"] is True


def test_capture_records_which_memory_keys_changed_never_their_values():
    """ "the extractor wrote dislikes_constraints" is the fact the model needs.

    What the user actually said is not, and it is exactly what would be
    embarrassing in a page shared around.
    """
    out = collect_driven._capture_turn(_hostile_turn())
    assert out["known_facts_keys_changed"] == ["dislikes_constraints", "identity"]
    assert "Jordan" not in json.dumps(out)
    assert "baggy" not in json.dumps(out)


def test_capture_reduces_matched_entity_to_a_boolean():
    """The one allowlisted string that comes from the user's own turn.

    Whether enrichment matched an entity is structural; which entity is content.
    """
    out = collect_driven._capture_turn(_hostile_turn())
    assert out["enrichment_routing"]["matched_entity"] is True
    assert "Aime" not in json.dumps(out)


def test_capture_reduces_knowledge_fired_to_a_count():
    out = collect_driven._capture_turn(_hostile_turn())
    assert out["knowledge_fired_count"] == 2
    assert "loafers" not in json.dumps(out)


def test_capture_drops_overlong_enum_values():
    """A field typed as a closed enum that arrives as a paragraph is not an enum."""
    turn = {"intent": "x" * 200, "brevity_directive": "roomy"}
    out = collect_driven._capture_turn(turn)
    assert "intent" not in out
    assert out["brevity_directive"] == "roomy"


def test_pipeline_capture_summarises_unlisted_values_instead_of_keeping_them():
    """[PIPELINE] lines carry entity names (`occasion='work thing'`).

    Values are kept only for keys known to be structural; everything else is
    reduced to present/absent.
    """
    handler = collect_driven._PipelineCapture()

    class _Rec:
        name = "test"

        def getMessage(self):
            return "[PIPELINE] stage=distillation | status=complete | occasion='dinner with Priya' | latency_ms=3037"

    handler.emit(_Rec())
    assert handler.stages[0]["stage"] == "distillation"
    assert handler.stages[0]["status"] == "complete"
    assert handler.stages[0]["latency_ms"] == "3037"
    assert handler.stages[0]["occasion"] == "<present>"
    assert "Priya" not in json.dumps(handler.stages)


# ---------------------------------------------------------------------------
# Conviction — computed, not transcribed
# ---------------------------------------------------------------------------


def test_conviction_asymmetry_is_by_source_not_by_confidence():
    """Board #80 summarised this as "the SAME 0.75 term ranks CORE positive / LEAN avoid".

    Running the real functions says otherwise: a 0.75 CONVERSATION term is the
    same tier on both paths. The floor keys off the source. Pinning the true
    shape so the artifact cannot drift back to the convenient summary.
    """
    probe = conviction_probe.probe()
    rows = {(r["source"], r["mentions"]): r for r in probe["matrix"]}

    conversation = rows[("conversation", 1)]
    assert conversation["avoid_confidence"] == 0.75
    assert conversation["avoid_tier"] == conversation["positive_tier"] == "medium"
    assert not conversation["asymmetric"]

    pinterest = rows[("pinterest", 1)]
    assert pinterest["avoid_tier"] == "medium"
    assert pinterest["positive_tier"] == "high"
    assert pinterest["asymmetric"]

    assert probe["asymmetry"]["exists"]
    assert set(probe["floor_sources"]) == {"onboarding_quiz", "pinterest"}


# ---------------------------------------------------------------------------
# Topology self-invalidation
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def resolved():
    static = collect(BACKEND)
    return static, topology.resolve(static, {"stages": [], "sessions": []}, BACKEND)


def test_every_declared_node_still_exists(resolved):
    """The anti-rot mechanism for the map itself.

    A node whose backing file or column has been deleted must render STALE, not
    quietly describe a system that no longer exists. If this fails, the topology
    is out of date — that is the test doing its job.
    """
    _, res = resolved
    stale = [
        (n["key"], n["missing_files"], n["unknown_columns"], n["unknown_functions"])
        for n in res["nodes"]
        if n["liveness"] == "stale"
    ]
    assert not stale, f"topology declares things that no longer exist: {stale}"


def test_no_flow_points_at_a_node_that_does_not_exist(resolved):
    _, res = resolved
    assert not [f for f in res["flows"] if f["broken"]]


def test_every_flow_is_labelled_with_what_moves(resolved):
    """An unlabelled arrow is decoration. Board #80 asked for what actually moves."""
    _, res = resolved
    unlabelled = [(f["src"], f["dst"]) for f in res["flows"] if not f["label"].strip()]
    assert not unlabelled


def test_hypotheses_all_resolve_to_a_verdict(resolved):
    static, _ = resolved
    hyps = topology.check_hypotheses(static, {"sessions": [], "skipped": True})
    assert len(hyps) == 5
    allowed = {"REFUTED", "CONFIRMED", "REFINED", "UNRESOLVED", "PARTLY REFUTED"}
    for h in hyps:
        assert h["verdict"] in allowed
        assert h["evidence"].strip()


def test_proactive_hypothesis_is_refuted(resolved):
    """The prototype's gap #4 has closed. Pin it so the artifact says so."""
    static, _ = resolved
    hyps = {h["n"]: h for h in topology.check_hypotheses(static, {"sessions": []})}
    assert hyps[1]["verdict"] == "REFUTED"


# ---------------------------------------------------------------------------
# The rendered artifact
# ---------------------------------------------------------------------------


def test_rendered_page_is_self_contained(tmp_path, resolved):
    """No external fetches. It has to open from file:// with no network."""
    static, res = resolved
    res = dict(res)
    res["hypotheses"] = topology.check_hypotheses(static, {"sessions": [], "skipped": True})
    driven = {"user_id": "(not run)", "sessions": [], "stages": [], "turn_count": 0, "skipped": True}
    payload = render.build_payload(
        static,
        driven,
        res,
        findings.all_findings(static, driven),
        conviction_probe.probe(),
        BACKEND,
    )
    path = render.write(payload, tmp_path)
    page = path.read_text()

    assert "<script src=" not in page
    assert 'rel="stylesheet"' not in page
    assert "https://" not in page.replace("https://api.openai.com", "")  # none expected at all
    assert "@import" not in page


def test_committed_artifact_contains_no_arc_transcript_text():
    """The end-to-end privacy guard, checked against what actually shipped.

    The allowlist tests prove the mechanism; this proves the OUTPUT. The phrases
    are taken from the scripted arc itself, so adding a turn automatically
    extends the check — nobody has to remember to update a list of banned
    strings. If the arc's own words cannot reach the artifact, neither can a
    real user's. This is not hypothetical: it caught `build_loop.occasion_applied`
    putting the seeded occasion into the shipped page.

    Matching is on three-word PHRASES rather than single words. Individual words
    produce false positives against the page's own prose and CSS — `white-space`
    tripped a word-level check on "white". A verbatim three-word run from a
    transcript is unambiguous.
    """
    artifacts = sorted((BACKEND.parent / "docs" / "system-model").glob("*"))
    if not artifacts:
        pytest.skip("model has not been generated in this checkout")

    phrases = set()
    for session in collect_driven.ARC:
        for turn in session.turns:
            for source in (turn.text, turn.camera_result or ""):
                words = re.findall(r"[a-z]+", source.lower())
                for i in range(len(words) - 2):
                    phrases.add(" ".join(words[i : i + 3]))

    leaked = {}
    for path in artifacts:
        text = " ".join(re.findall(r"[a-z]+", path.read_text(errors="replace").lower()))
        hits = sorted(p for p in phrases if p in text)
        if hits:
            leaked[path.name] = hits
    assert not leaked, f"arc transcript text reached the committed artifact: {leaked}"


def test_write_only_findings_carry_the_candidate_caveat(resolved):
    """Board #88/#89: the caveat rides on the finding, not on a methodology note.

    A write-only verdict is high-recall, not proof — function-argument reads are
    not tracked. The failure mode this guards is someone deleting a column on the
    artifact's authority, at which moment they are looking at the finding and not
    at the README.
    """
    static, _ = resolved
    write_only = [f for f in findings.derive_static(static) if f["severity"] == "write-only"]
    assert write_only, "expected at least one write-only finding to check"
    for finding in write_only:
        assert finding["candidate_only"] is True
        assert "CANDIDATE" in finding["detail"]
        assert "function argument" in finding["detail"]


def test_rendered_page_marks_asserted_findings_distinctly(tmp_path, resolved):
    """Board #81's hard requirement: derived and asserted must not look alike."""
    static, res = resolved
    res = dict(res)
    res["hypotheses"] = topology.check_hypotheses(static, {"sessions": []})
    driven = {"user_id": "(not run)", "sessions": [], "stages": [], "turn_count": 0, "skipped": True}
    payload = render.build_payload(
        static,
        driven,
        res,
        findings.all_findings(static, driven),
        conviction_probe.probe(),
        BACKEND,
    )
    page = render.write(payload, tmp_path).read_text()
    assert ".finding.asserted{" in page
    assert ".finding.derived-static{" in page
    assert ".finding.derived-driven{" in page
    for asserted in payload["findings"]["asserted"]:
        assert asserted["owner"]
        assert asserted["dated"]
