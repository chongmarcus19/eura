"""
The second cache breakpoint, and the guard that keeps it honest.

`PersonaClient._anthropic_system_blocks` splits the cached prefix at the
core/conditional boundary (docs/analysis/PROMPT_CACHE_THRASH.md, Option A) by
matching a string it rebuilds from two PRIVATE names in the prompt module,
`_CORE_SECTIONS` and `_PROMPT_SECTIONS`. That coupling is deliberate — the
cleaner alternative (a marker constant emitted by `build_coaching_prompt`) edits
`prompts/eura_coaching_system.py`, whose section order is load-bearing for
recency weighting and is on the do-not-modify list.

The coupling's failure mode is what this file exists for. If those names are
renamed, or a section moves out of the core, or a substitution lands above the
boundary, the `startswith` match stops matching and the split QUIETLY NO-OPS:
no exception, no wrong output, just the single breakpoint again and roughly
double the prefix cost, invisibly. That is strictly worse than never having
split. So these tests assert the split actually LANDS on a real assembled
prompt — three blocks, non-empty core, the size we think, the core surviving
a conditional flip — rather than merely that the code path is reachable.

If you renamed something in the prompt module and landed here: the split is now
a no-op in production. Re-derive the boundary in `_core_section_body()`; do not
delete the assertion.

PROMPT TAIL STABILISATION (2026-09-16) added a second, larger guarantee on top,
and the two are tested separately below because they fail for different reasons.
`build_coaching_prompt()` now emits `TURN_TAIL_MARKER` between the session-stable
sections and everything per-turn, and `_split_turn_tail()` relocates that tail
onto the user message — so the SYSTEM MESSAGE IS BYTE-IDENTICAL from turn to turn
within a session. That is the property the cost case rests on: the decisive
two-arm test measured 99.7% cached on an identical system message and 0.0% on the
production shape, with 21k-28k tokens of shared prefix already in place, so prefix
length demonstrably was not the mechanism. Identity is.

The failure mode here is quiet in the same way: put a per-turn value above the
marker and nothing breaks, nothing errors, and the cached share silently goes to
zero on OpenAI. `test_system_message_is_byte_identical_across_a_session` is what
makes that loud. It is also the test that fails if someone adds a new conditional
section and forgets to classify it — which is the expected way for this to rot.

The older tests below still exercise `_anthropic_system_blocks` on an UNSPLIT
prompt. That is the legacy path (warmkeeper, anything assembled before the marker
existed), not what a live coaching turn sends; they are kept because that path is
still reachable and still has to degrade correctly.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.llm.persona_client as pc_mod
from prompts.eura_coaching_system import TURN_TAIL_MARKER, build_coaching_prompt
from services.llm.persona_client import _SESSION_CONTEXT_MARKER, _TURN_TAIL_MARKER, PersonaClient

# Anthropic allows 4 cache_control breakpoints per request; the coaching call uses 2.
MAX_BREAKPOINTS = 4

# Sonnet 4.6's minimum cacheable prefix is 2,048 tokens — below it, a breakpoint
# silently does not cache (no error, `cache_creation_input_tokens: 0`). Asserting
# tokens would mean a live count_tokens call, so this is a deliberately loose char
# proxy: 16,000 chars is >2x the 2,048-token minimum at even a pessimistic
# 4 chars/token, and ~3x below the ~50,000 chars the core actually measures. It
# trips only if the core has been genuinely gutted.
MIN_CORE_CHARS = 16_000

# Measured 72% of the cached prefix (by tokens, and by chars with EURA_SHOP_ENABLED=true).
# The whole saving is this ratio: at 72%, a conditional flip rewrites 28% instead of 100%.
MIN_CORE_SHARE = 0.60

_IDENTITY = {
    "synthesized_anchor": "quiet-luxury minimalist — clean, understated, nothing loud",
    "user_phrasing": ["simple but sharp", "nothing that looks like it's trying"],
    "confidence": 0.72,
}

BASE_CTX = {
    "transcript": "what should I wear to dinner tonight",
    "modality": "voice",
    "camera_active": False,
    "camera_available": True,
    "current_state": "idle",
    "taste_identity": _IDENTITY,
}


def _prompt(**overlay) -> str:
    # disable_knowledge_injection keeps this offline and deterministic. The knowledge
    # and brand blocks render below the SESSION CONTEXT marker anyway, so they are not
    # part of what is being split here.
    return build_coaching_prompt({**BASE_CTX, **overlay}, disable_knowledge_injection=True)


def _blocks(**overlay) -> list[dict]:
    return PersonaClient._anthropic_system_blocks(_prompt(**overlay))


def _cached(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b.get("cache_control")]


def _system(**overlay) -> str:
    """The system message a live coaching turn actually sends — post-relocation."""
    return PersonaClient._split_turn_tail(_prompt(**overlay), "Your response:")[0]


def _user(**overlay) -> str:
    """The user message a live coaching turn actually sends — post-relocation."""
    return PersonaClient._split_turn_tail(_prompt(**overlay), "Your response:")[1]


# ---------------------------------------------------------------------------
# IDENTITY — the property the OpenAI cost case rests on
# ---------------------------------------------------------------------------

#: Overlays that each flip at least one volatile gate. Every one of these happens
#: inside a single real session, which is exactly why they cannot live above the
#: marker. Keep adding to this list as conditionals are added.
_MID_SESSION_FLIPS = [
    ("camera opens", {"camera_active": True}),
    ("camera declined", {"camera_declined": True}),
    ("FSM enters coaching_*", {"current_state": "coaching_outfit"}),
    ("user closes", {"user_closed": True}),
    ("backchannel turn", {"filler_turn": True}),
    ("teach-me intent", {"intent": "fashion_question"}),
    ("outfit already stated", {"outfit_already_stated": True}),
    ("outfit locked", {"outfit_locked": True}),
    ("purchase question", {"purchase_question": True}),
    ("items on the table", {"item_state": {"items": [{"name": "navy blazer"}], "accepted": ["navy blazer"]}}),
    ("a second occasion", {"occasions": [{"name": "wedding"}, {"name": "client dinner"}]}),
    ("a deictic referent", {"deictic_subject": "the blazer"}),
]


@pytest.mark.parametrize("label,overlay", _MID_SESSION_FLIPS, ids=[c[0] for c in _MID_SESSION_FLIPS])
def test_system_message_is_byte_identical_across_a_session(label, overlay):
    """A mid-session state change must not move a single byte of the system message.

    This is the whole cost case. Measured two-arm at 20s spacing: a byte-identical
    system message cached 99.7%, and the production shape cached 0.0% while already
    sharing a 21,000-28,000 token prefix. So a change that merely SHORTENS the diff
    is worth nothing here — only identity is. If this fails, a per-turn value is
    rendering above TURN_TAIL_MARKER; the usual cause is a new conditional section
    that was never added to `_VOLATILE_CONDITIONALS`.
    """
    baseline = _system()
    assert _system(**overlay) == baseline, (
        f"'{label}' moved the system message. Every OpenAI cache read in the session is "
        f"now lost (measured: 0.0% cached when the system message differs anywhere). "
        f"Classify the section that moved into _VOLATILE_CONDITIONALS."
    )


@pytest.mark.parametrize("label,overlay", _MID_SESSION_FLIPS, ids=[c[0] for c in _MID_SESSION_FLIPS])
def test_the_flip_still_reaches_the_model_on_the_user_message(label, overlay):
    """The other half, and the one that makes the test above meaningful.

    Identity is trivially achievable by dropping content. These overlays are chosen
    to each move a gate, so the relocated tail MUST differ — otherwise this file is
    asserting that the prompt ignores state, which is the failure it would look like.
    """
    assert _user(**overlay) != _user(), f"'{label}' changed nothing at all — the fixture no longer moves a gate"


def test_the_marker_never_reaches_the_model():
    """It is deliberately ugly so a leak is visible. It must still never leak."""
    system, user = PersonaClient._split_turn_tail(_prompt(), "Your response:")
    assert "[[TURN_TAIL]]" not in system
    assert "[[TURN_TAIL]]" not in user


def test_the_marker_is_emitted_exactly_once_even_when_nothing_volatile_renders():
    """The boundary has to be deterministic, not shape-dependent. A prompt that
    emitted the marker only when something rendered would split at a different byte
    on quiet turns — which is the bug this whole change exists to remove."""
    for overlay in ({}, {"camera_active": True}, {"user_closed": True, "verdict": None}):
        assert _prompt(**overlay).count(TURN_TAIL_MARKER) == 1


def test_the_two_marker_constants_have_not_drifted():
    """`persona_client` mirrors the constant rather than importing the prompt module
    (import-graph weight). A mirror that drifts costs 9x and raises nothing."""
    assert _TURN_TAIL_MARKER == TURN_TAIL_MARKER


def test_relocation_moves_no_bytes_and_keeps_the_injection_point_adjacent():
    """Content and its ORDER are unchanged — only the role boundary moves.

    The adjacency assertion is the load-bearing half. The position-proximate
    injections land immediately before "User said:", and the register's A/B is that
    adjacency to the user turn is what makes them fire (prose bans moved 0/6 lanes;
    the same content injected adjacent moved 6/6). Prepending the volatile sections
    above them is fine; anything landing BETWEEN them and the marker is not.
    """
    prompt = _prompt()
    system, user = PersonaClient._split_turn_tail(prompt, "Your response:")
    assert system + user.removesuffix("\n\nYour response:") == prompt.replace(TURN_TAIL_MARKER, "")
    assert user.index("User said:") > user.index("SESSION CONTEXT")
    assert user.rstrip().endswith("Your response:")


def test_the_turn_record_still_sees_the_per_turn_block(monkeypatch):
    """The relocation must not starve `turn_record`.

    `record_prompt` splits on SESSION CONTEXT and stores the volatile block verbatim on
    every turn, because that block is what distinguishes "she ignored a known preference"
    from "the preference never reached the prompt". Hand it the POST-split system message
    and it records prefix_split=False and a constant per-session hash — the instrument
    goes quiet with no error, which is the exact failure turn_record's own comment warns
    about. So the client records the ASSEMBLED prompt, not what it put on the wire.
    """
    seen: list[str] = []
    monkeypatch.setattr(pc_mod.turn_record, "record_prompt", lambda p: seen.append(p or ""))

    client = PersonaClient.__new__(PersonaClient)
    client.task = "persona_response"
    client.provider = "anthropic"
    client.model = "claude-sonnet-4-6"
    client._client = None

    async def _boom(**kwargs):
        raise RuntimeError("stop before the wire")

    class _Messages:
        create = staticmethod(_boom)

    client._client = type("C", (), {"messages": _Messages()})()

    import asyncio

    with pytest.raises(RuntimeError):
        asyncio.run(client.analyze_with_text_async(prompt="Your response:", system_message=_prompt()))

    assert seen, "record_prompt was never called"
    assert _SESSION_CONTEXT_MARKER in seen[0], "the per-turn block never reached the turn record"


def test_split_is_a_no_op_off_the_coaching_path():
    """Intent classification, the rating prompt, the warmkeeper's synthetic message."""
    assert PersonaClient._split_turn_tail("a prompt with no markers", "hi") == ("a prompt with no markers", "hi")
    assert PersonaClient._split_turn_tail(None, "hi") == (None, "hi")


def test_the_relocated_system_message_is_two_cached_blocks_and_nothing_uncached():
    """Step 2 of the plan, after the relocation: the breakpoint that is left to place
    is core/stable, and there is no per-turn block in the system message any more.

    Both blocks are cached because both are session-stable. The second still earns its
    place: a STABLE gate can flip once — the occasion becomes known at turn 3, a taste
    anchor loads — and when it does only the smaller block should be repaid.
    """
    blocks = PersonaClient._anthropic_system_blocks(_system())

    assert len(blocks) == 2, f"expected [core][stable conditionals], got {len(blocks)}"
    assert all(b.get("cache_control") for b in blocks), "a system block is uncached — nothing per-turn should be left"
    assert all(b["text"] for b in blocks)
    assert "".join(b["text"] for b in blocks) == _system(), "the block split moved bytes"
    assert _SESSION_CONTEXT_MARKER not in _system(), "SESSION CONTEXT is still in the system message"


def test_discovering_the_occasion_mid_session_moves_nothing():
    """`occasion_floor` / `sensitive_occasion` / `no_color_analysis` are stable BY GATE —
    they arrive once, at the turn the occasion is named, and never leave. They are
    classified volatile anyway, so that the floor discipline keeps its position against
    `floor_context`, `floor_qualify` and `floor_tradeoff`, which are the sections that
    act on it. The side effect is this: discovering the occasion, which used to be a
    guaranteed mid-session cache write, is now free."""
    assert _system(occasion=None) == _system(occasion="funeral on saturday")


def test_a_stable_gate_flipping_once_rewrites_only_the_second_block():
    """What CAN still move the system message: the taste anchor, which is substituted
    from the user's row and can be rewritten at session end. That is the one flip the
    surviving core/stable breakpoint exists to contain — and it must not reach core."""
    before = PersonaClient._anthropic_system_blocks(_system(taste_identity=None))
    after = PersonaClient._anthropic_system_blocks(_system())

    assert before[0]["text"] == after[0]["text"], "the taste anchor rewrote the core block"
    assert before[1]["text"] != after[1]["text"], "the anchor did not reach the stable tail — check the fixture"


def test_every_conditional_is_deliberately_classified():
    """A new section must not be able to default into the cached prefix.

    `_VOLATILE_CONDITIONALS` is a deny-list, so an unclassified addition lands in the
    STABLE group by default — and if its gate moves mid-session, the whole cached
    prefix is lost on OpenAI with no error and no other failing test. Pinning both
    memberships makes adding a section a decision rather than an omission. If you
    landed here after adding one: classify it by the rule at `_VOLATILE_CONDITIONALS`
    (volatile if its gate reads a key that can change between two turns of one
    session, or its body carries a per-turn {token}), then update this list.
    """
    from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _CONDITIONAL_STABLE, _VOLATILE_CONDITIONALS

    assert sorted(_CONDITIONAL_STABLE) == sorted(
        [
            # The two that must render FIRST — their own comment says the position is
            # load-bearing, and stable renders before volatile, so they keep it.
            "accessory_default_elevation",
            "low_verbal_probe",
            # Flag-gated and mutually exclusive; neither can move mid-session.
            "commerce_active",
            "commerce_ban",
            # Modality-gated; a session does not change from voice to text.
            "commerce_text_list_format",
            # Loaded once per session from the user's row.
            "first_session",
            "taste_identity",
        ]
    )
    # Not a subset — a stale name here would silently stop classifying anything.
    assert _VOLATILE_CONDITIONALS.issubset(set(_CONDITIONAL_SECTIONS))
    assert set(_CONDITIONAL_STABLE) | _VOLATILE_CONDITIONALS == set(_CONDITIONAL_SECTIONS)


def test_verdict_active_is_still_last_of_everything():
    """Its own comment: the job is overriding two CORE sections, and only last
    position clears every other conditional too. It is last of VOLATILE, and
    VOLATILE renders after STABLE, so it is last overall — assert both halves."""
    from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _CONDITIONAL_VOLATILE

    assert list(_CONDITIONAL_VOLATILE)[-1] == "verdict_active"
    assert list(_CONDITIONAL_SECTIONS)[-1] == "verdict_active"


def test_documented_override_relationships_survive_the_split(monkeypatch):
    """The split's whole safety argument is that relative order inside each group is
    untouched, so every 'X renders after the thing it overrides' comment still holds.
    These are the four the table calls out by name."""
    from prompts.eura_coaching_system import _CD1_ACCESSORY_EARNED, _CD4_LOW_INFO_DEFAULT, _PROMPT_SECTIONS

    # Both CD arms OFF — production behaviour, and the arm in which these two sections
    # render at all. An inherited flag is how a control arm gets treated (test_cd_relocation).
    monkeypatch.setenv(_CD1_ACCESSORY_EARNED, "0")
    monkeypatch.setenv(_CD4_LOW_INFO_DEFAULT, "0")

    p = build_coaching_prompt(
        {
            **BASE_CTX,
            "camera_available": False,
            "shop_search_empty": True,
            "user_closed": True,
            "verdict": None,
        },
        disable_knowledge_injection=True,
    )

    def _at(name: str) -> int:
        body = _PROMPT_SECTIONS[name]
        idx = p.find(body)
        assert idx >= 0, f"{name} did not render — fixture no longer exercises it"
        return idx

    # accessory_default_elevation / low_verbal_probe are first on purpose: they were
    # CORE, and rendering them last would give the words MORE authority than the move
    # was supposed to preserve.
    assert _at("accessory_default_elevation") < _at("voice_mode")
    assert _at("low_verbal_probe") < _at("voice_mode")
    # The camera trio overrides voice_mode by sitting after it.
    assert _at("camera_unavailable") > _at("voice_mode")
    # The commerce overrides sit after commerce_active.
    assert _at("commerce_empty_search") > _at("commerce_active")

    # conversation_closed is deliberately above verdict_active. Asserted on the render
    # ORDER rather than a rendered prompt, because the two cannot coincide on one turn
    # (a closure turn is not a photo-bearing rating turn) — which is the whole reason
    # the table could place them adjacently in the first place.
    from prompts.eura_coaching_system import _CONDITIONAL_VOLATILE

    order = list(_CONDITIONAL_VOLATILE)
    assert order.index("conversation_closed") < order.index("verdict_active")


def test_the_stable_system_message_is_the_majority_of_the_prompt():
    """Rung 3 of the plan's ladder is ~76% of the assembled prompt held identical.
    Measured 84% at the time of writing. Below ~36% terra costs more than Sonnet,
    so this floor is set well above the point where the decision would flip."""
    system, user = PersonaClient._split_turn_tail(_prompt(), "Your response:")
    share = len(system) / (len(system) + len(user))
    assert share >= 0.70, f"only {share:.0%} of the prompt is session-stable (was 84%)"


# ---------------------------------------------------------------------------
# The split lands — these are the tests that must fail loudly, not degrade
#
# LEGACY SHAPE. These call `_anthropic_system_blocks` on an UNSPLIT prompt, which
# is what the warmkeeper and anything assembled before the marker existed still
# send. A live coaching turn no longer looks like this — see the identity tests
# above for that path — but this one is still reachable and still has to degrade
# to one breakpoint rather than to a mis-split.
# ---------------------------------------------------------------------------


def test_core_section_body_is_derivable():
    """The private-name coupling holds. Empty here = split is a silent no-op in prod."""
    core = PersonaClient._core_section_body()
    assert core, (
        "_core_section_body() returned nothing — _CORE_SECTIONS / _PROMPT_SECTIONS could not "
        "be read from prompts.eura_coaching_system. The second cache breakpoint is now a "
        "no-op and prefix cost has silently doubled. Re-derive the boundary."
    )


def test_real_coaching_prompt_splits_into_three_blocks():
    """[core][conditional tail][per-turn] on an actually-assembled coaching prompt."""
    blocks = _blocks()

    assert len(blocks) == 3, (
        f"expected [core][tail][volatile], got {len(blocks)} block(s). The core body is no "
        "longer a literal prefix of the cached half — a section moved, was renamed, or a "
        "substitution now lands above the boundary. The split has fallen back to one "
        "breakpoint and the thrash fix is inactive."
    )
    core, tail, volatile = blocks
    assert core["text"], "core block is empty"
    assert tail["text"], "conditional tail block is empty"
    assert core["cache_control"]["type"] == "ephemeral"
    assert tail["cache_control"]["type"] == "ephemeral"
    assert "cache_control" not in volatile, "the per-turn block must never be cached"
    assert volatile["text"].startswith(_SESSION_CONTEXT_MARKER)


def test_core_block_clears_the_minimum_cacheable_prefix():
    """Under Sonnet 4.6's 2,048-token floor a breakpoint caches nothing, silently."""
    core = _blocks()[0]["text"]
    assert len(core) >= MIN_CORE_CHARS, (
        f"core block is {len(core):,} chars, under the {MIN_CORE_CHARS:,}-char floor. It may no "
        "longer clear Sonnet 4.6's 2,048-token minimum cacheable prefix, in which case the "
        "first breakpoint silently does not cache. Re-measure with scripts/cache_prefix_probe.py."
    )


def test_core_is_the_majority_of_the_cached_prefix():
    """The saving IS this ratio — 72% measured. Below ~60% the fix stops paying."""
    blocks = _blocks()
    stable_chars = len(blocks[0]["text"]) + len(blocks[1]["text"])
    share = len(blocks[0]["text"]) / stable_chars
    assert share >= MIN_CORE_SHARE, (
        f"core is only {share:.0%} of the cached prefix (was 72%). Sections have migrated from "
        "_CORE_SECTIONS into the conditional tail, so a flip now rewrites more than it used to. "
        "Re-run scripts/cache_prefix_probe.py and re-check the economics."
    )


def test_split_changes_no_bytes_of_the_prompt():
    """Option A moves nothing. Concatenated blocks must equal the prompt exactly —
    token order is what recency weighting is a property of."""
    prompt = _prompt()
    assert "".join(b["text"] for b in PersonaClient._anthropic_system_blocks(prompt)) == prompt


def test_stays_within_the_breakpoint_budget():
    assert len(_cached(_blocks())) <= MAX_BREAKPOINTS


# ---------------------------------------------------------------------------
# What the split buys: a conditional flip must not touch the core
# ---------------------------------------------------------------------------


def test_camera_flip_moves_only_the_tail():
    """voice_mode drops when the camera opens — ranked #3 in the arc's write causes."""
    off = PersonaClient._anthropic_system_blocks(_prompt(camera_active=False))
    on = PersonaClient._anthropic_system_blocks(_prompt(camera_active=True))

    assert off[0]["text"] == on[0]["text"], "camera flip rewrote the core block — no saving"
    assert off[1]["text"] != on[1]["text"], "camera flip did not change the tail — check the fixture"


def test_taste_identity_rewording_moves_only_the_tail():
    """The dominant write cause in the measured arc: the anchor is substituted per
    session, so this is the flip the breakpoint most needs to contain."""
    a = PersonaClient._anthropic_system_blocks(_prompt())
    b = PersonaClient._anthropic_system_blocks(
        _prompt(taste_identity={**_IDENTITY, "synthesized_anchor": "workwear-leaning minimalist"})
    )

    assert a[0]["text"] == b[0]["text"], "a reworded taste anchor rewrote the core block"
    assert a[1]["text"] != b[1]["text"], "the anchor did not reach the tail — check the fixture"


def test_escalation_flip_moves_only_the_tail():
    """Entering/leaving a coaching_* FSM state."""
    idle = PersonaClient._anthropic_system_blocks(_prompt(current_state="idle"))
    coaching = PersonaClient._anthropic_system_blocks(_prompt(current_state="coaching_outfit"))

    assert idle[0]["text"] == coaching[0]["text"]
    assert idle[1]["text"] != coaching[1]["text"]


# ---------------------------------------------------------------------------
# Fallbacks degrade to today's behaviour — never to a mis-split
# ---------------------------------------------------------------------------


def test_falls_back_to_one_breakpoint_when_core_is_underivable(monkeypatch):
    """Renamed private names → single cached block, exactly as before Option A."""
    monkeypatch.setattr(PersonaClient, "_core_section_body", staticmethod(lambda: ""))
    blocks = _blocks()

    assert len(blocks) == 2
    assert blocks[0]["cache_control"]["type"] == "ephemeral"
    assert "cache_control" not in blocks[1]


def test_falls_back_when_core_is_no_longer_a_literal_prefix(monkeypatch):
    """A reorder must not produce a split at the wrong place — it must produce no split."""
    monkeypatch.setattr(PersonaClient, "_core_section_body", staticmethod(lambda: "NOT THE PROMPT HEAD"))
    prompt = _prompt()
    blocks = PersonaClient._anthropic_system_blocks(prompt)

    assert len(blocks) == 2
    assert "".join(b["text"] for b in blocks) == prompt


def test_no_empty_block_when_nothing_conditional_renders(monkeypatch):
    """Degenerate case: core == the whole stable half. An empty text block is
    rejected by the API, so this must collapse to one cached block."""
    stable = "CORE ONLY"
    monkeypatch.setattr(PersonaClient, "_core_section_body", staticmethod(lambda: stable))
    blocks = PersonaClient._anthropic_system_blocks(stable + _SESSION_CONTEXT_MARKER + "Mode: voice")

    assert len(blocks) == 2
    assert all(b["text"] for b in blocks)


def test_non_coaching_prompt_still_caches_whole_thing():
    blocks = PersonaClient._anthropic_system_blocks("a prompt with no session divider")
    assert len(blocks) == 1
    assert blocks[0]["cache_control"]["type"] == "ephemeral"


# ---------------------------------------------------------------------------
# The prefix-hash instrument
# ---------------------------------------------------------------------------


def test_prefix_hashes_label_both_cached_blocks():
    hashes = PersonaClient._cache_prefix_hashes(_blocks())
    core_part, tail_part = hashes.split(",")

    assert core_part.startswith("core:")
    assert tail_part.startswith("tail:")
    assert len(core_part.split(":")[1]) == 8
    assert core_part.split(":")[1] != tail_part.split(":")[1]


def test_prefix_hash_pins_the_block_that_moved():
    """The whole point of hashing BOTH: a write on the arc log must say which
    block was rebuilt. Same core hash + changed tail hash = a cheap tail write."""
    off = PersonaClient._cache_prefix_hashes(PersonaClient._anthropic_system_blocks(_prompt(camera_active=False)))
    on = PersonaClient._cache_prefix_hashes(PersonaClient._anthropic_system_blocks(_prompt(camera_active=True)))

    assert off.split(",")[0] == on.split(",")[0], "core hash moved on a camera flip"
    assert off.split(",")[1] != on.split(",")[1], "tail hash did not move on a camera flip"


def test_prefix_hash_is_stable_for_an_identical_prompt():
    assert PersonaClient._cache_prefix_hashes(_blocks()) == PersonaClient._cache_prefix_hashes(_blocks())


def test_prefix_hash_labels_a_single_cached_block():
    blocks = PersonaClient._anthropic_system_blocks("no divider here")
    assert PersonaClient._cache_prefix_hashes(blocks).startswith("prefix:")


@pytest.mark.parametrize("blocks", [None, [], [{"type": "text", "text": "x"}]])
def test_prefix_hash_empty_when_nothing_is_cached(blocks):
    assert PersonaClient._cache_prefix_hashes(blocks) == ""


# ---------------------------------------------------------------------------
# The reader on the other end of the instrument
#
# scripts/cache_thrash_audit.py parses the [PIPELINE] line. rich hard-wraps that
# line at the terminal width — mid-token — and the audit's unwrap() rejoins the
# pieces with a space, so a real log arrives as "core:16a123b7,tai l:90a4a5df".
# A parser that stops at the first whitespace reads a truncated payload, drops
# the tail hash, and reports core-only moves forever: an instrument that is
# confidently wrong. That is a silent failure, so it gets a test.
# ---------------------------------------------------------------------------


def _audit_module():
    import importlib.util

    path = Path(__file__).parent.parent / "scripts" / "cache_thrash_audit.py"
    spec = importlib.util.spec_from_file_location("cache_thrash_audit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_LINE = (
    "[PIPELINE] stage=coaching_llm | task=persona_response | provider=anthropic | "
    "model=claude-sonnet-4-6 | resp_chars=120 | finish=end_turn | latency_ms=2300 | "
    "cache_read=17900 | cache_write=0 | input_tok=1200"
)


@pytest.mark.parametrize(
    "payload",
    [
        "core:16a123b7,tail:90a4a5df",  # unwrapped
        "core:16a123b7,tai l:90a4a5df",  # wrapped mid-label
        "core:16a1 23b7,tail:90a4a5df",  # wrapped mid-hex
        # A level-less line (bare timestamp) rejoined onto the end of the record.
        # Seen once in a real 51-call arc; an anchored regex dropped the whole call.
        "core:16a123b7,tail:90a4a5df [07/23/2026 14:22:31] next record",
    ],
)
def test_audit_recovers_both_hashes_through_log_wrapping(payload):
    audit = _audit_module()
    match = audit._CALL.search(f"{_LINE} | prefix_hash={payload}")

    assert match, "audit stopped matching the [PIPELINE] line"
    assert audit._split_hashes(match["hashes"]) == {"core": "16a123b7", "tail": "90a4a5df"}


def test_audit_still_parses_a_log_from_before_the_instrument():
    """Old arc logs carry no prefix_hash — they must audit, minus attribution."""
    audit = _audit_module()
    match = audit._CALL.search(_LINE)

    assert match and int(match["read"]) == 17900
    assert audit._split_hashes(match["hashes"]) == {}


def test_audit_names_the_block_that_moved():
    audit = _audit_module()
    prev = {"hashes": {"core": "aaaaaaaa", "tail": "bbbbbbbb"}}

    assert audit._moved_blocks({"hashes": {"core": "aaaaaaaa", "tail": "cccccccc"}}, prev) == ["tail"]
    assert audit._moved_blocks({"hashes": {"core": "dddddddd", "tail": "bbbbbbbb"}}, prev) == ["core"]
    assert audit._moved_blocks({"hashes": {}}, prev) == []


# ---------------------------------------------------------------------------
# prompt_chars — per-block sizes beside the hashes
# ---------------------------------------------------------------------------


def _sized_blocks(core: str, tail: str, session: str) -> list[dict]:
    return [
        {"type": "text", "text": core, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": tail, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": session},
    ]


def test_block_sizes_split_core_tail_and_the_uncached_suffix():
    """The SPLIT is the point. `stage=prompt_assembly` already logs the total; what it cannot
    say is which of the three blocks grew, and they have different economics — the two cached
    blocks are read at 0.1x, the suffix is re-read at full price every turn."""
    out = PersonaClient._cache_block_sizes(_sized_blocks("a" * 100, "b" * 40, "c" * 25))

    assert out == "core:100,tail:40,session:25,total:165"


def test_block_sizes_counts_the_uncached_suffix_in_the_total():
    """Leaving the per-turn block out would understate exactly the thing most likely to be
    quietly growing — it is paid in full on every turn, not once per session."""
    out = PersonaClient._cache_block_sizes(_sized_blocks("a" * 10, "b" * 10, "c" * 500))

    assert "session:500" in out and out.endswith("total:520")


def test_block_sizes_handles_the_single_cached_block_fallback():
    """Non-coaching prompts have no SESSION CONTEXT marker -> one block, labelled `prefix`."""
    one = [{"type": "text", "text": "x" * 77, "cache_control": {"type": "ephemeral"}}]

    assert PersonaClient._cache_block_sizes(one) == "prefix:77,total:77"


def test_block_sizes_is_empty_when_there_are_no_blocks():
    assert PersonaClient._cache_block_sizes(None) == ""
    assert PersonaClient._cache_block_sizes([]) == ""


def test_prefix_hash_is_still_the_LAST_field_on_the_pipeline_line():
    """THE REGRESSION THIS PINS, which I shipped and backed out before it landed.

    `cache_thrash_audit._CALL` captures prefix_hash with `.*` to end of record, on the invariant
    written into its own comment: prefix_hash is the last field on the line. prompt_chars appended
    AFTER it lands inside the hashes group and gets fed to `_split_hashes`, which survives today
    only by luck — `_HASH_PAIR` wants exactly 8 hex chars, so a block sized in
    [10000000, 99999999] would register as a bogus hash named `core` or `total`.

    Asserting on the source is deliberate: the failure is an ORDERING one, and a test that builds
    its own string cannot see the order the f-string actually emits.
    """
    import inspect

    from services.llm import persona_client

    src = inspect.getsource(persona_client)

    assert "resp_chars={len(content)}{_sizes}" in src, "prompt_chars must sit in the .*? span before finish="
    assert "{_cache}{_hashes}" in src, "prefix_hash must stay LAST — see cache_thrash_audit._CALL"
    assert "{_sizes}{_hashes}" not in src, "prompt_chars between input_tok and prefix_hash kills attribution"


def test_audit_still_parses_the_line_with_prompt_chars_present():
    """End to end: the real audit regex, against a line carrying the new field."""
    audit = _audit_module()
    line = (
        _LINE.replace(
            "resp_chars=120", "resp_chars=120 | prompt_chars=core:49812,tail:39104,session:24301,total:113217"
        )
        + " | prefix_hash=core:16a123b7,tail:90a4a5df"
    )
    match = audit._CALL.search(line)

    assert match and int(match["read"]) == 17900
    assert audit._split_hashes(match["hashes"]) == {"core": "16a123b7", "tail": "90a4a5df"}


# ---------------------------------------------------------------------------
# Cache TTL — extended (1h) vs the 5-minute default
# ---------------------------------------------------------------------------


def _ttl_of(blocks: list[dict]) -> list:
    return [b["cache_control"].get("ttl") for b in blocks if b.get("cache_control")]


def test_every_cached_block_carries_the_ttl(monkeypatch):
    """Both breakpoints or neither. One block on 1h and the other on 5m means the tail expires
    out from under a still-live core, which is a write nobody would think to look for."""
    monkeypatch.setattr(pc_mod, "_CACHE_TTL", "1h")
    blocks = _blocks()

    assert _ttl_of(blocks) == ["1h", "1h"]


def test_default_ttl_leaves_the_field_off_entirely(monkeypatch):
    """NOT `ttl: "5m"`. Anthropic's default is 5 minutes and the field is optional; sending it
    explicitly is a shape we have not verified, and the cheap write is the one we want by default
    at volume anyway."""
    monkeypatch.setattr(pc_mod, "_CACHE_TTL", "5m")
    blocks = _blocks()

    assert _ttl_of(blocks) == [None, None]
    assert all(b["cache_control"] == {"type": "ephemeral"} for b in blocks if b.get("cache_control"))


def test_an_unrecognised_ttl_falls_back_to_the_cheap_write(monkeypatch):
    """A typo in Railway must not silently buy the 2x write premium. Only the literal "1h" opts in."""
    for value in ("1hr", "60m", "", "true", "3600", "1 h"):
        monkeypatch.setattr(pc_mod, "_CACHE_TTL", value)
        assert _ttl_of(_blocks()) == [None, None], f"{value!r} should not opt into the extended TTL"


def test_the_env_value_is_normalised_before_it_is_compared():
    """`EURA_PROMPT_CACHE_TTL="1H "` in Railway must still opt in — a stray case or space in a
    dashboard field should not quietly cost the extended TTL its whole purpose.

    Tests the PURE normaliser rather than reloading the module: `importlib.reload` swaps
    `PersonaClient` and `LAST_CALL_CAPTURE` for fresh objects while eura_mcp.diagnostics and the
    rewrite-snapshot tests still hold the old ones, which is an order-dependent flake to buy one
    assertion."""
    assert pc_mod._normalize_cache_ttl("1H ") == "1h"
    assert pc_mod._normalize_cache_ttl("1h") == "1h"
    assert pc_mod._normalize_cache_ttl(None) == "5m", "unset env must take the cheap write"


def test_the_shipped_default_is_the_cheap_write():
    """THE DEFAULT IS LOAD-BEARING because nothing sets this in Railway — whatever is written here
    is what production runs. It was "1h", reasoned from the CORE block being stable between
    sessions, which ignored that the TAIL is rewritten on most turns (5 of 43 conditional gates
    flip mid-session). On a ~9.1k block rewritten that often, an hour is a ~60% surcharge charged
    over and over. Measured: turn 3 read 18,842 / wrote 9,134; turn 4 read 18,842 / wrote 9,152."""
    import inspect

    src = inspect.getsource(pc_mod)

    assert 'os.getenv("EURA_PROMPT_CACHE_TTL", "5m")' in src, "the unset-env default must be the cheap write"
    for miss in ("1hr", "60m", "", "true", "3600", "1 h"):
        assert pc_mod._normalize_cache_ttl(miss) == "5m", f"{miss!r} must not opt in"


def test_each_block_gets_its_own_cache_control_dict(monkeypatch):
    """A shared literal would let a caller mutating one block's cache_control retag the others —
    these dicts go straight into a request body."""
    monkeypatch.setattr(pc_mod, "_CACHE_TTL", "1h")
    blocks = _blocks()
    cached = [b for b in blocks if b.get("cache_control")]

    assert cached[0]["cache_control"] is not cached[1]["cache_control"]
