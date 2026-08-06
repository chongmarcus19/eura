"""ROUND 1 INSTRUMENTATION — the recorded coaching message must be the real one (board #636).

Pure, no LLM/DB/network. Everything here is a pure function of a synthetic verdict.

WHY THIS FILE EXISTS. The Round 1 capture records what coaching received so that a bad line can be
attributed to the renderer, to coaching, or to upstream. That record is only worth anything if it is
FAITHFUL, and the two ways it can quietly stop being faithful are both invisible in the output:

  1. THE SPLIT. The row stores the variable head and the file header stores the static tail, once per
     key. If CHOOSE_RULE is ever edited, `partition` finds nothing, and without a test the capture
     would keep writing rows that look fine and reconstruct to nothing. Asserting LOSSLESSNESS —
     head + tail == the message the narrator built, byte for byte — is the only check that catches it.

  2. THE KEY. The tail depends on disposition AND analysis_mode AND occasion_known. A key that names
     fewer of those would collide, and the second row through would silently reconstruct with the
     first row's tail. That corrupts the record rather than failing it.

The third test guards the FINDING the split exists to expose: the head must carry BOTH the fix_line
imperative and the bridge bullet. Board #635 corrected #634 on exactly this point — the break and the
bridge DO both reach coaching, and what differs is that one of them arrives wearing an instruction.
If a future change moves the split point above fix_line, that correction becomes unobservable and the
capture silently stops answering the question it was built for.
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
for p in (str(_BACKEND), str(_BACKEND / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import voice_baseline as vb  # noqa: E402

from controller.handlers.rating_handlers import _build_fork_rating_user_msg  # noqa: E402
from prompts.reasoner_advisor import CHOOSE_RULE  # noqa: E402

_OCCASION = "a corporate office"
_SAID = "is this ok for work"

_MINOR = [{"id": "b1", "mechanic": "proportion", "what": "hems pool over the shoes", "severity": "minor"}]
_HEM_FIX = [{"rank": 1, "fix": "get the trousers hemmed to a clean break", "taste_direction": "street"}]
_BRIDGE = {
    "occasion_fit": "borderline",
    "bridge": "swap the outerwear for a tailored blazer",
    "what_clashes": "more fashion-forward than corporate office attire",
}


def _verdict(disposition, breaks, fixes, situation=None, occasion=_OCCASION):
    v = {
        "derived": {"disposition": disposition},
        "subject": {"occasion": occasion},
        "verdict_block": {
            "verdict": {"judgment": "clean lines"},
            "whats_carrying_it": "the tailored jacket",
            "breaks": breaks,
            "mechanics": {"proportion": {"assessment": "pooling at the hem", "status": "minor"}},
        },
        "fit_block": {"fixes": fixes, "register": "steer", "recognition": "a step off his lane"},
    }
    if situation is not None:
        v["situation_block"] = situation
    return v


def _fresh():
    """The tail cache is module state; a test that depends on cache order is a flaky test."""
    vb._FORK_TAILS.clear()


def test_split_is_lossless():
    """head + the stored tail rebuilds the narrator's message EXACTLY. This is the whole contract."""
    _fresh()
    v = _verdict("almost", _MINOR, _HEM_FIX, _BRIDGE)
    fields = vb._fork_msg_fields(v, _SAID, _OCCASION)
    expected = _build_fork_rating_user_msg(v, _SAID, _OCCASION, False, True)

    assert fields["fork_msg_tail_key"] != "UNSPLIT", "CHOOSE_RULE no longer splits the message"
    rebuilt = fields["fork_msg_head"] + vb._FORK_TAILS[fields["fork_msg_tail_key"]]
    assert rebuilt == expected, "head + tail is not the message coaching received"


def test_static_rule_blocks_do_not_land_on_the_row():
    """The point of the split (#636 Q1): the row carries nothing that is identical on every row."""
    _fresh()
    fields = vb._fork_msg_fields(_verdict("yes", [], []), _SAID, _OCCASION)
    head = fields["fork_msg_head"]
    assert CHOOSE_RULE not in head
    assert "STRICT RULES" not in head


def test_head_carries_both_moves():
    """Board #635's correction, pinned — and UPDATED BY ROUND 3, which is why it is asserted on
    CONTENT rather than on phrasing now.

    The original form asserted the literal strings "the one to voice is the top-ranked" and "the one
    move that bridges it". Round 3 (#654) deliberately removed the first: when a garment move and an
    occasion move both exist they are now rendered as PEERS, because the imperative was what made the
    garment fix win 6 of 6 on the harm cell. The test correctly failed on that change.

    What the test is actually for survives the rewording: BOTH MOVES MUST BE IN THE RECORDED HEAD. If
    the head/tail split ever moves above the move list, pattern 1 becomes unobservable in the capture
    and no amount of after-arm data would show it. Asserting the fix TEXT and the bridge TEXT rather
    than the sentence around them means the next rewording does not break this again."""
    _fresh()
    head = vb._fork_msg_fields(_verdict("almost", _MINOR, _HEM_FIX, _BRIDGE), _SAID, _OCCASION)["fork_msg_head"]
    assert "get the trousers hemmed to a clean break" in head, "the garment move fell outside the head"
    assert "swap the outerwear for a tailored blazer" in head, "the occasion move is not in the head"


def test_bridge_suppressed_when_a_garment_fix_exists():
    """rating_handlers.py: `if occasion_driven and bridge and not handed_fix` — the bridge is only
    ever handed over when NO garment fix exists. This is the counter behind pattern 1."""
    _fresh()
    fields = vb._fork_msg_fields(_verdict("almost", _MINOR, _HEM_FIX, _BRIDGE), _SAID, _OCCASION)
    assert fields["bridge_suppressed_by_garment_fix"] is True
    assert fields["handed_fix_is_bridge"] is False


def test_bridge_is_handed_over_when_no_garment_fix_exists():
    """The complement. Both booleans are recorded because either alone is unreadable — a False on
    the first can mean 'the bridge won' or 'there was no bridge to lose'."""
    _fresh()
    fields = vb._fork_msg_fields(_verdict("almost", [], [], _BRIDGE), _SAID, _OCCASION)
    assert fields["bridge_suppressed_by_garment_fix"] is False
    assert fields["handed_fix_is_bridge"] is True


def test_guard_rejected_verdict_records_none_not_empty_string():
    """A malformed verdict makes the narrator fall back to prod, so there IS no fork message. None
    and "" mean different things and the rate of the first one matters."""
    _fresh()
    fields = vb._fork_msg_fields({"derived": {"disposition": "maybe"}}, _SAID, _OCCASION)
    assert fields["fork_msg_head"] is None
    assert fields["fork_msg_tail_key"] is None


def test_tail_key_names_everything_the_tail_depends_on():
    """A key that under-specifies would collide and reconstruct a row with another row's tail. The
    length hint varies with analysis_mode, so the key must carry it even though this script pins it."""
    _fresh()
    key = vb._fork_msg_fields(_verdict("yes", [], []), _SAID, _OCCASION)["fork_msg_tail_key"]
    assert "analysis=" in key and "occasion_known=" in key, f"tail key under-specified: {key!r}"


def test_conflicting_tail_under_one_key_degrades_to_unsplit_rather_than_corrupting():
    """If a tail ever disagrees with the one already stored for its key, the row must keep the whole
    message. Storing the head against a tail that is not its own is silent data corruption."""
    _fresh()
    v = _verdict("yes", [], [])
    key = vb._fork_msg_fields(v, _SAID, _OCCASION)["fork_msg_tail_key"]
    vb._FORK_TAILS[key] = "a tail this message never had"
    fields = vb._fork_msg_fields(v, _SAID, _OCCASION)
    assert fields["fork_msg_tail_key"] == "UNSPLIT"
    assert CHOOSE_RULE in fields["fork_msg_head"], "UNSPLIT must fall back to the FULL message"


def test_profiles_are_crossed_over_every_case():
    """#636 item 3. The confound was a profile baked into each case tuple; the fix is the cross.
    A 4-tuple sneaking back into CASES would silently restore it."""
    assert all(len(c) == 3 for c in vb.CASES), "a CASES row still carries a baked-in profile"
    assert len(vb.PROFILES) == 2
    assert len(vb.CASES) * len(vb.PROFILES) == 16


def test_rows_reads_both_the_round1_object_and_the_legacy_list(tmp_path):
    """measure() writes {"static": ..., "rows": [...]}; every arm before Round 1 wrote a bare list.
    compare() has to read both or the older arms stop being comparable the moment this lands."""
    legacy = tmp_path / "voice_before.json"
    legacy.write_text('[{"line": "old arm"}]', encoding="utf-8")
    assert vb._rows(legacy) == [{"line": "old arm"}]

    round1 = tmp_path / "voice_matrix_r1.json"
    round1.write_text('{"static": {"fork_msg_tails": {}}, "rows": [{"line": "new arm"}]}', encoding="utf-8")
    assert vb._rows(round1) == [{"line": "new arm"}]


def test_rows_names_the_missing_arm_instead_of_tracebacking(tmp_path):
    """voice_before.json is not on main — it lives on the unmerged seam branch. --compare therefore
    hits a missing file FIRST, and a raw FileNotFoundError does not tell you which arm to capture."""
    import pytest

    with pytest.raises(SystemExit) as excinfo:
        vb._rows(tmp_path / "voice_after.json")
    assert "voice_after.json" in str(excinfo.value)
