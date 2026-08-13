"""Unit tests for the Look schema + authoring intake + PR gate (piece 1 of the
look-resolution prototype, board #149).

Fully offline: no LLM, no SerpAPI, no network. The PR step's git + gh are faked via
an injected `runner` (same pattern as test_brand_graph_pr). Drafting itself is
external (Eura via the prompt), so there is no model call to stub — the prompt
builder just returns a string.

Run:  cd backend && pytest tests/test_looks.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.mart.harness import looks as looks_mod
from services.mart.harness.looks import (
    VALID_SLOTS,
    Look,
    Role,
    append_look_records,
    get_look_set,
    list_look_sets,
    load_looks_file,
    validate_look,
)
from services.mart.harness.looks_intake import (
    accept_batch,
    build_look_generation_prompt,
    review_batch,
    to_look_record,
)
from services.mart.harness.looks_pr import _LOOKS_REL, open_look_pr

# --- A complete, valid candidate look (dict form, as Eura would draft) ----------


def _candidate(look_id="rugged_casual_fall", **over):
    base = {
        "look_id": look_id,
        "name": "Rugged-Casual Fall",
        "taste_lane": "rugged-casual fall",
        # R3 Pass F (item 6): the lane in brand-graph vocabulary. Required on any look that lands
        # in an official set file — it is the only field taste selection and taste ordering read.
        "taste_tags": ["outdoor", "workwear"],
        "palette": "earthy / muted / warm",
        "silhouette": "relaxed top, tapered bottom",
        "roles": [
            {
                "slot": "outer",
                "canonical_category": "outerwear",
                "descriptor": "heavy flannel overshirt",
                "palette_hint": "rust / faded olive",
                "required": True,
                "eura_pov": "A 12oz brushed flannel CPO, not a thin shirt-jacket — it has to read as the layer.",
            },
            {
                "slot": "base",
                "canonical_category": "tees",
                "descriptor": "heavyweight tee",
                "eura_pov": "Plain, ecru not white — warm whites sit better in an earthy palette.",
            },
            {
                "slot": "bottom",
                "canonical_category": "denim",  # alias-free canonical
                "descriptor": "straight-leg raw denim",
                "eura_pov": "Mid-wash, straight not skinny — balances the boxy overshirt.",
            },
            {
                "slot": "feet",
                "canonical_category": "boots",
                "descriptor": "moc-toe leather boots",
                "eura_pov": "Amber leather picks up the rust; a moc toe keeps it casual, not dressy.",
            },
        ],
        "eura_pov": "The overshirt is the hero; everything else is a quiet warm-earth backdrop so it can speak.",
    }
    base.update(over)
    return base


# === Role schema ================================================================


def test_role_valid_construction():
    r = Role(slot="outer", canonical_category="outerwear", descriptor="flannel CPO")
    assert r.slot == "outer" and r.canonical_category == "outerwear"
    assert r.required is True


def test_role_bad_slot_raises():
    with pytest.raises(ValueError, match="not in the 8-layer taxonomy"):
        Role(slot="jacket", canonical_category="outerwear", descriptor="x")


def test_role_category_alias_resolves():
    # 'jeans' is a CATEGORY_ALIASES entry -> 'denim'; the role should store the canonical.
    r = Role(slot="bottom", canonical_category="jeans", descriptor="straight denim")
    assert r.canonical_category == "denim"


def test_role_unresolved_category_raises():
    with pytest.raises(ValueError, match="does not resolve"):
        Role(slot="bottom", canonical_category="not_a_garment", descriptor="x")


def test_role_blank_descriptor_raises():
    with pytest.raises(ValueError, match="descriptor"):
        Role(slot="base", canonical_category="tees", descriptor="  ")


def test_valid_slots_are_the_eight():
    assert {"under", "base", "mid", "outer", "bottom", "full", "feet", "accent"} == VALID_SLOTS


# === Look schema ================================================================


def test_look_coerces_role_dicts():
    lk = Look.from_dict(_candidate())
    assert all(isinstance(r, Role) for r in lk.roles)
    assert lk.slots() == ["outer", "base", "bottom", "feet"]
    assert len(lk.required_roles()) == 4


def test_look_bad_status_raises():
    with pytest.raises(ValueError, match="status"):
        Look.from_dict(_candidate(status="published"))


def test_look_empty_id_raises():
    with pytest.raises(ValueError):
        Look.from_dict(_candidate(look_id=""))


def test_look_round_trips_through_dict():
    lk = Look.from_dict(_candidate())
    again = Look.from_dict(lk.to_dict())
    assert again.to_dict() == lk.to_dict()


# === validate_look (dict linter) ================================================


def test_validate_look_clean():
    res = validate_look(_candidate())
    assert res["errors"] == []


def test_validate_look_missing_fields():
    res = validate_look({"name": "x"})
    joined = " ".join(res["errors"])
    assert "look_id" in joined and "taste_lane" in joined and "palette" in joined and "roles" in joined


def test_validate_look_bad_slot_and_category_are_errors():
    bad = _candidate(roles=[{"slot": "hat", "canonical_category": "nope", "descriptor": "x"}])
    res = validate_look(bad)
    joined = " ".join(res["errors"])
    assert "slot" in joined and "does not resolve" in joined


def test_validate_look_missing_pov_is_warning_not_error():
    c = _candidate(eura_pov="")
    res = validate_look(c)
    assert res["errors"] == []  # not blocking
    assert any("look-level eura_pov" in w for w in res["warnings"])


def test_look_gender_defaults_to_men():
    # CD Pass C (C2): pre-Pass-C look data had no gender; it must read as the men-first launch set.
    lk = Look.from_dict(_candidate())  # _candidate has no gender key
    assert lk.gender == "men"


def test_look_gender_round_trips():
    lk = Look.from_dict(_candidate(gender="women"))
    assert lk.gender == "women"
    assert Look.from_dict(lk.to_dict()).gender == "women"


def test_validate_look_missing_gender_is_warning_not_error():
    res = validate_look(_candidate())  # no gender key
    assert res["errors"] == []
    assert any("gender" in w for w in res["warnings"])


def test_validate_look_unrecognized_gender_is_error():
    res = validate_look(_candidate(gender="nonbinary-unknown"))
    assert any("gender" in e for e in res["errors"])


def test_filter_looks_by_gender():
    from services.mart.harness.looks import filter_looks_by_gender

    mens = get_look_set("eura_mart_looks")  # all authored looks are mens
    assert mens, "expected the authored look set to be non-empty"
    assert filter_looks_by_gender(mens, "men") == mens  # men keeps all
    assert filter_looks_by_gender(mens, "women") == []  # NO fall-back -> standalone-only feed
    # an unrecognized / absent persona gender defaults to men-first, so mens looks still show.
    assert filter_looks_by_gender(mens, "") == mens


def test_validate_look_empty_roles_is_error():
    res = validate_look(_candidate(roles=[]))
    assert any("roles" in e for e in res["errors"])


# === Registry + persistence =====================================================


def test_list_look_sets_has_v1():
    assert "eura_mart_looks" in list_look_sets()


def test_get_unknown_set_raises():
    with pytest.raises(ValueError, match="Unknown look set"):
        get_look_set("looks_v999")


def test_load_missing_file_is_empty(tmp_path):
    assert load_looks_file(tmp_path / "nope.json") == []


def test_load_empty_file_is_empty(tmp_path):
    p = tmp_path / "eura_mart_looks.json"
    p.write_text("[]\n", encoding="utf-8")
    assert load_looks_file(p) == []


def test_load_malformed_json_raises(tmp_path):
    p = tmp_path / "eura_mart_looks.json"
    p.write_text("{not json}", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        load_looks_file(p)


def test_load_non_array_raises(tmp_path):
    p = tmp_path / "eura_mart_looks.json"
    p.write_text(json.dumps(_candidate()), encoding="utf-8")  # a bare object, not an array
    with pytest.raises(ValueError, match="expected a JSON array"):
        load_looks_file(p)


def test_load_invalid_element_raises_with_index(tmp_path):
    bad = _candidate(roles=[{"slot": "hat", "canonical_category": "nope", "descriptor": "x"}])
    p = tmp_path / "eura_mart_looks.json"
    p.write_text(json.dumps([_candidate(), bad]), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\[1\]"):
        load_looks_file(p)


def test_append_and_reload_round_trip(tmp_path, monkeypatch):
    # Point the set's data dir at a tmp dir so we never touch the real eura_mart_looks.json.
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    n = append_look_records([to_look_record(_candidate())], set_id="eura_mart_looks")
    assert n == 1
    loaded = get_look_set("eura_mart_looks")
    assert len(loaded) == 1 and loaded[0].look_id == "rugged_casual_fall"


def test_append_accumulates_into_one_json_array(tmp_path, monkeypatch):
    # The core "Eura keeps adding to the one official file" behavior: successive
    # appends accumulate, and the file stays a single valid JSON array.
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    append_look_records([to_look_record(_candidate(look_id="a"))], set_id="eura_mart_looks")
    append_look_records([to_look_record(_candidate(look_id="b"))], set_id="eura_mart_looks")
    f = tmp_path / "eura_mart_looks.json"
    parsed = json.loads(f.read_text(encoding="utf-8"))
    assert isinstance(parsed, list) and [lk["look_id"] for lk in parsed] == ["a", "b"]
    assert {lk.look_id for lk in get_look_set("eura_mart_looks")} == {"a", "b"}


def test_append_rejects_invalid_record(tmp_path, monkeypatch):
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    with pytest.raises(ValueError):
        append_look_records([{"name": "no roles, no id"}], set_id="eura_mart_looks")


# === Intake (review / to_look_record / prompt) ==================================


def test_review_batch_new_dup_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    append_look_records([to_look_record(_candidate(look_id="already_here"))], set_id="eura_mart_looks")

    new = _candidate(look_id="fresh_look")
    dup = _candidate(look_id="already_here")
    invalid = _candidate(look_id="broken", roles=[{"slot": "hat", "canonical_category": "nope", "descriptor": "x"}])

    res = review_batch([new, dup, invalid], set_id="eura_mart_looks")
    by_id = {r["look_id"]: r["status"] for r in res["rows"]}
    assert by_id["fresh_look"] == "NEW"
    assert by_id["already_here"] == "DUP"
    assert by_id["broken"] == "INVALID"
    assert res["summary"] == {"total": 3, "new": 1, "dup": 1, "invalid": 1}


def test_review_dedups_within_batch():
    # Two candidates with the SAME new look_id in one batch: first NEW, second DUP.
    a = _candidate(look_id="same_id", name="A")
    b = _candidate(look_id="same_id", name="B")
    res = review_batch([a, b], set_id="eura_mart_looks")
    statuses = [r["status"] for r in res["rows"]]
    assert statuses == ["NEW", "DUP"]
    assert res["summary"]["new"] == 1 and res["summary"]["dup"] == 1


def test_review_fills_look_id_from_name():
    c = _candidate()
    del c["look_id"]
    c["name"] = "Smart Casual Spring"
    res = review_batch([c], set_id="eura_mart_looks")
    assert res["rows"][0]["look_id"] == "smart_casual_spring"


def test_accept_batch_writes_only_new_and_accumulates(tmp_path, monkeypatch):
    # The MCP-exposed write path (accept_looks). The "Eura keeps adding to the one
    # official file" flow: a re-run with a dup writes nothing for it, only the new look.
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    r1 = accept_batch([_candidate(look_id="a", name="A"), _candidate(look_id="b", name="B")], set_id="eura_mart_looks")
    assert r1["written"] == 2 and set(r1["accepted_ids"]) == {"a", "b"}
    # Eura re-runs: one dup (a) + one new (c) -> only c is written, no duplicate 'a'.
    r2 = accept_batch([_candidate(look_id="a", name="A2"), _candidate(look_id="c", name="C")], set_id="eura_mart_looks")
    assert r2["written"] == 1 and r2["accepted_ids"] == ["c"]
    assert r2["summary"] == {"total": 2, "new": 1, "dup": 1, "invalid": 0}
    assert {lk.look_id for lk in get_look_set("eura_mart_looks")} == {"a", "b", "c"}


def test_accept_batch_skips_invalid(tmp_path, monkeypatch):
    # An invalid candidate (bad slot/category) never reaches disk; the good one does.
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    good = _candidate(look_id="ok")
    bad = _candidate(look_id="bad", roles=[{"slot": "hat", "canonical_category": "nope", "descriptor": "x"}])
    res = accept_batch([good, bad], set_id="eura_mart_looks")
    assert res["written"] == 1 and res["accepted_ids"] == ["ok"]
    assert {lk.look_id for lk in get_look_set("eura_mart_looks")} == {"ok"}


def test_to_look_record_keeps_pov_and_canonicalizes():
    rec = to_look_record(
        _candidate(
            roles=[
                {"slot": "bottom", "canonical_category": "jeans", "descriptor": "denim", "eura_pov": "straight cut"},
            ]
        )
    )
    # Eura's POV is KEPT (unlike brand eura_take which is blanked), category canonicalized.
    assert rec["eura_pov"]
    assert rec["roles"][0]["canonical_category"] == "denim"
    assert rec["roles"][0]["eura_pov"] == "straight cut"
    assert rec["status"] == "drafted"


def test_to_look_record_field_order():
    rec = to_look_record(_candidate())
    keys = list(rec.keys())
    assert keys.index("look_id") < keys.index("roles") < keys.index("status")


def test_generation_prompt_has_vocab_and_lane():
    prompt = build_look_generation_prompt("old-money summer", count=2)
    assert "old-money summer" in prompt
    for slot in VALID_SLOTS:
        assert slot in prompt
    assert "outerwear" in prompt and "denim" in prompt  # canonical categories inline
    assert "eura_pov" in prompt and "REQUIRED" in prompt


def test_generation_prompt_lists_existing_ids_to_avoid(tmp_path, monkeypatch):
    monkeypatch.setattr(looks_mod, "_LOOKS_DIR", tmp_path)
    append_look_records([to_look_record(_candidate(look_id="taken_id"))], set_id="eura_mart_looks")
    prompt = build_look_generation_prompt("rugged-casual fall")
    assert "taken_id" in prompt


# === PR gate (faked git/gh) =====================================================


def _fake_runner(*, open_pr_branch=None, status="M backend/.../eura_mart_looks.json", pr_url="https://gh/pull/7"):
    calls: list[list[str]] = []

    def run(cmd, *, cwd=None):
        calls.append(cmd)
        if cmd[:3] == ["gh", "pr", "list"]:
            return json.dumps([{"number": 7, "headRefName": open_pr_branch}] if open_pr_branch else [])
        if cmd[:2] == ["git", "status"]:
            return status
        if cmd[:3] == ["gh", "pr", "create"]:
            return pr_url + "\n"
        return ""

    run.calls = calls
    return run


def _seed_looks(tmp_path):
    (tmp_path / _LOOKS_REL).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _LOOKS_REL).write_text(json.dumps(_candidate()) + "\n", encoding="utf-8")


def test_pr_creates_new_when_none_open(tmp_path):
    _seed_looks(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    out = open_look_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["created"] is True and out["branch"] == "looks-update-T"
    assert out["pr_url"] == "https://gh/pull/7"
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree add -b looks-update-T" in c for c in cmds)
    assert any(c.startswith("gh pr create") for c in cmds)


def test_pr_reuses_open_pr(tmp_path):
    _seed_looks(tmp_path)
    run = _fake_runner(open_pr_branch="looks-update-OLD")
    out = open_look_pr(runner=run, repo_root=tmp_path)
    assert out.get("updated_pr") is True and out["branch"] == "looks-update-OLD"
    cmds = [" ".join(c) for c in run.calls]
    assert not any(c.startswith("gh pr create") for c in cmds)


def test_pr_noop_when_unchanged(tmp_path):
    _seed_looks(tmp_path)
    run = _fake_runner(open_pr_branch=None, status="")
    out = open_look_pr(runner=run, repo_root=tmp_path, stamp="T")
    assert out["changed"] is False
    cmds = [" ".join(c) for c in run.calls]
    assert not any("commit" in c for c in cmds)


def test_pr_worktree_always_cleaned_up(tmp_path):
    _seed_looks(tmp_path)
    run = _fake_runner(open_pr_branch=None)
    open_look_pr(runner=run, repo_root=tmp_path, stamp="T")
    cmds = [" ".join(c) for c in run.calls]
    assert any("worktree remove --force" in c for c in cmds)


# ---------------------------------------------------------------------------
# R3 Pass F (item 6) — taste_tags: the lane in brand-graph vocabulary.
# ---------------------------------------------------------------------------


def test_taste_tags_must_be_real_graph_taste_directions():
    """The vocabulary gap this field closes: `taste_lane` was free text, so a look could claim any
    lane at all and the brand side — a controlled vocabulary — would never hear it. An unresolvable
    tag reaches no brand and moves no score, so it fails loudly at construction.

    BOARD 102: the invalid example was `gorpcore` until the board-73 expansion made it a real
    direction, at which point this stopped raising. Third fixture this round chosen as "definitely
    not in the vocabulary" that the vocabulary then absorbed (after `avant-garde` and
    `elevated basics`) — re-pointed rather than relaxed, so the claim still bites."""
    from services.mart.harness.looks import Look, taste_vocabulary

    with pytest.raises(ValueError, match="taste_tags"):
        Look(look_id="x", name="X", taste_lane="whatever", palette="p", taste_tags=["cottagecore"])

    # Every real graph tag is accepted, and normalized to lowercase on the way in.
    for tag in taste_vocabulary():
        assert Look(look_id="x", name="X", taste_lane="l", palette="p", taste_tags=[tag.upper()]).taste_tags == [tag]


def test_the_vocabulary_comes_from_the_graph_not_the_brand_gate_copy():
    """`brand_gate._GRAPH_TAGS` WAS a hardcoded literal duplicate of the real vocabulary; board 71
    made it `set(TASTE_DIRECTIONS)`, so the two can no longer drift. Reading the copy here would
    still make looks a third
    consumer of a duplicate and turn a latent drift into a live one."""
    from services.fashion.brand_graph import taste_direction_vocabulary
    from services.mart.harness.looks import taste_vocabulary

    assert taste_vocabulary() == frozenset(taste_direction_vocabulary())


def test_an_authored_look_file_requires_taste_tags_but_an_adhoc_look_does_not(tmp_path):
    """Two tiers, deliberately. The FILE loader is where authoring happens, so that is where the
    field is mandatory; ad-hoc `Look(...)` construction (fixtures, a one-off MCP look) stays legal
    without tags and simply carries no lane signal."""
    from services.mart.harness.looks import Look, load_looks_file

    assert Look(look_id="x", name="X", taste_lane="l", palette="p").taste_tags == []

    rec = _candidate()
    rec.pop("taste_tags")
    path = tmp_path / "looks.json"
    path.write_text(json.dumps([rec]), encoding="utf-8")
    with pytest.raises(ValueError, match="taste_tags is required"):
        load_looks_file(path)


def test_validate_look_reports_taste_tags_the_same_way_the_dataclass_does():
    """The linter mirrors the dataclass gate — the same way slot and canonical_category are
    checked in both — so intake can grade a candidate without constructing a Look."""
    assert validate_look(_candidate())["errors"] == []
    assert any("taste_tags" in e for e in validate_look(_candidate(taste_tags=["nonsense"]))["errors"])
    missing = dict(_candidate())
    missing.pop("taste_tags")
    assert any("taste_tags" in e for e in validate_look(missing)["errors"])


def test_the_four_shipped_looks_cover_the_lanes_they_claim():
    """The authored mapping, pinned. If a lane's tags change, this is the test that says so."""
    from services.mart.harness.looks import get_look_set

    assert {lk.look_id: lk.taste_tags for lk in get_look_set("eura_mart_looks")} == {
        "rugged_casual_fall": ["outdoor", "workwear"],
        "old_money_weekend": ["classic", "prep"],
        "streetwear_everyday": ["streetwear"],
        "minimalist_smart_casual": ["minimalist"],
    }


def test_intake_carries_taste_tags_to_disk_and_asks_for_them():
    """`to_look_record` filters by an explicit field-order list, so a field absent from that list
    is silently DROPPED on the way to disk — and every new look would then fail the loader gate."""
    from services.mart.harness.looks_intake import build_look_generation_prompt, to_look_record

    assert to_look_record(_candidate())["taste_tags"] == ["outdoor", "workwear"]
    prompt = build_look_generation_prompt("techwear")
    assert "taste_tags" in prompt and "workwear" in prompt
