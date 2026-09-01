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
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.llm.persona_client as pc_mod
from prompts.eura_coaching_system import build_coaching_prompt
from services.llm.persona_client import _SESSION_CONTEXT_MARKER, PersonaClient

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


# ---------------------------------------------------------------------------
# The split lands — these are the tests that must fail loudly, not degrade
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
