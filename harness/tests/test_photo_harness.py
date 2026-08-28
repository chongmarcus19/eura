"""The photo seam: folder families for the audit, pinned images for the coach.

Board CAMERA-AND-IMAGE-TESTING-2026-08-26, parts A1-A7. Everything here guards a failure
that is SILENT rather than loud — which is why each one is worth a test:

  * a gender filter emptying a pool writes a valid batch of zero and exits clean
  * an unregistered folder falling back to the outfit bank produces cells that look
    graded and are not
  * a pinned image dropped in transit produces a photo run with a clean text scorecard
  * two Drive files sharing one name make every result citing that photo unattributable

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo root:
    python -m pytest harness/tests/test_photo_harness.py -v
"""

from __future__ import annotations

import asyncio
import shlex
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "backend"))

from harness.coach_drive import PACKS  # noqa: E402
from harness.coach_loop import run_coach_loop  # noqa: E402
from harness.persona_driver import PersonaDriver  # noqa: E402
from harness.pipeline_audit import families as fam  # noqa: E402
from harness.remote_mcp import drive_client, ssh_runner  # noqa: E402
from harness.remote_mcp.config import Config  # noqa: E402
from harness.scenario import Persona  # noqa: E402


# --------------------------------------------------------------------------
# A1/A5 — the family registry
# --------------------------------------------------------------------------

def test_default_is_the_control_arm_alone():
    """The whole compatibility promise: a caller that never heard of `folders` runs
    exactly the batch it ran before."""
    assert fam.resolve_all(None) == [fam.CONTROL]
    assert fam.resolve_all("") == [fam.CONTROL]
    assert fam.resolve_all([]) == [fam.CONTROL]


def test_all_is_every_family_in_one_batch():
    """A4 — one invocation covers every folder, because the idle watchdog would stop the
    box between sequential waves."""
    assert fam.resolve_all("all") == list(fam.ALL)
    assert len(fam.ALL) == 7


def test_a_folder_name_resolves_without_matching_its_punctuation():
    assert fam.resolve("Eura flat garments") == "flat_garment"
    assert fam.resolve("eura product page/ screenshot") == "product_screenshot"
    # The board wrote the junk folder with a hyphen; Drive spells it with a slash.
    assert fam.resolve("Eura Junk-Non-clothing") == "junk"
    assert fam.resolve("Eura Junk/Non-clothing") == "junk"


def test_an_unregistered_folder_is_refused_and_never_defaults():
    """The silent failure this exists to stop: falling back to the outfit bank would pair
    a flat garment with 'does this work for a funeral' and score the result."""
    with pytest.raises(fam.FamilyError) as e:
        fam.resolve_all("Eura Some New Folder")
    assert "no photo family registered" in str(e.value)
    assert "families.py" in str(e.value)


def test_only_the_control_arm_is_gender_filtered():
    """A1 — a shirt on the floor has no gender, and filtering it against a persona roster
    empties the pool without failing."""
    assert fam.FAMILIES[fam.CONTROL]["gender_filtered"] is True
    for fid in fam.ALL:
        if fid != fam.CONTROL:
            assert fam.FAMILIES[fid]["gender_filtered"] is False


def test_every_family_carries_its_own_two_scenarios_with_unique_ids():
    rt = fam.tests_roundtrip()
    assert rt["ok"], rt["problems"]
    for fid in fam.ALL:
        if fid == fam.CONTROL:
            continue
        assert len(fam.scenarios_for(fid)) == 2


def test_the_junk_pair_includes_a_turn_with_no_utterance_at_all():
    """A5 names it explicitly, and it is the only cell in the suite where every stage
    runs bare — what a mis-tapped camera actually produces."""
    bare = [s for s in fam.scenarios_for("junk") if not s.get("said")]
    assert len(bare) == 1
    assert bare[0]["occasion"] is None


def test_the_control_arm_has_no_fixed_pair_because_the_selector_owns_it():
    with pytest.raises(fam.FamilyError):
        fam.scenarios_for(fam.CONTROL)


def test_batch_for_matches_the_selector_output_shape():
    """`run.py` and `build_report.py` must need no branch below the batch, so the shape a
    family produces is the shape the shared selector produces."""
    b = fam.batch_for("celebrity", ["a.jpg", "b.jpg", "c.jpg"])
    assert b["photo_count"] == 3
    p = b["photos"][0]
    assert set(p) == {"filename", "category", "scenarios"}
    assert p["category"] == "celebrity"
    assert [s["id"] for s in p["scenarios"]] == ["CE1", "CE2"]


def test_batch_for_runs_every_photo_when_no_count_is_given():
    names = [f"p{i}.jpg" for i in range(6)]
    assert fam.batch_for("degraded", names)["photo_count"] == 6
    assert fam.batch_for("degraded", names, count=2)["photo_count"] == 2


# --------------------------------------------------------------------------
# A1/A2 — what the box is actually told to run
# --------------------------------------------------------------------------

@pytest.fixture
def cfg() -> Config:
    return Config(
        instance_id="i-test",
        region="us-east-1",
        ssh_key="/nowhere/key.cer",
        ssh_user="ubuntu",
        ssh_host="",
        drive_folder_id=None,
        remote_repo="/home/ubuntu/eura-repo",
        remote_venv="/home/ubuntu/eura-venv",
    )


@pytest.fixture
def captured(monkeypatch) -> list[str]:
    seen: list[str] = []

    def fake(cfg, host, cmd, timeout=60):
        seen.append(cmd)
        return "STARTED"

    monkeypatch.setattr(ssh_runner, "run_ssh", fake)
    return seen


def test_trigger_audit_forwards_folders_and_omits_it_by_default(cfg, captured):
    ssh_runner.trigger_audit(cfg, "1.2.3.4", count=2, folders="junk,degraded")
    assert "--folders junk,degraded" in captured[0]

    ssh_runner.trigger_audit(cfg, "1.2.3.4", count=2)
    assert "--folders" not in captured[1]


def test_the_eta_describes_the_batch_not_the_outfit_arm(cfg, captured):
    """`count` caps the outfit arm only; six other families run their whole folders. An ETA
    off `count` said 35 minutes for a ~95-minute run, and the ETA is what someone reads to
    decide whether the box has hung."""
    r = ssh_runner.trigger_audit(cfg, "1.2.3.4", count=10, folders="all", photos=27)
    assert r["photos"] == 27
    assert r["eta_minutes"] == int(27 * 3.5)

    # No total resolvable (no Drive credentials) falls back to the old estimate rather than
    # failing the launch.
    r2 = ssh_runner.trigger_audit(cfg, "1.2.3.4", count=10)
    assert r2["photos"] == 10


def test_trigger_coach_forwards_the_photo_arguments(cfg, captured):
    ssh_runner.trigger_coach(
        cfg, "1.2.3.4", persona="smoke_jordan", turns=4,
        verdict_photo="mens_casual_office_look_18",
        photo_folder="Eura Visual QA (pipeline)", photo_turn=3,
    )
    cmd = captured[0]
    assert "--verdict-photo mens_casual_office_look_18" in cmd
    assert "--photo-turn 3" in cmd
    # The driver command is itself quoted into `bash -lc '...'`, so the folder's own
    # quoting is doubled. Unwrap it once rather than asserting against the escape soup —
    # what matters is that the box receives the folder name intact.
    inner = cmd.split("bash -lc ", 1)[1].rsplit(" >> ", 1)[0]
    assert "--photo-folder 'Eura Visual QA (pipeline)'" in " ".join(shlex.split(inner))


def test_trigger_coach_says_nothing_about_photos_when_there_are_none(cfg, captured):
    """The X1/X3 lesson: a flag with no path from the trigger is a capability that does
    not exist. The inverse matters too — an unasked-for flag must not appear."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", turns=4)
    assert "--verdict-photo" not in captured[0]
    assert "--photo-folder" not in captured[0]
    assert "--photo-turn" not in captured[0]


def test_a_pack_that_pins_images_needs_no_flags_of_its_own(cfg, captured):
    """A pack carries its images the way it carries its words, so the trigger names the
    pack and nothing else."""
    ssh_runner.trigger_coach(cfg, "1.2.3.4", persona="smoke_jordan", pack="photo_cold")
    assert "--pack photo_cold" in captured[0]
    assert "--verdict-photo" not in captured[0]


# --------------------------------------------------------------------------
# A7 — validation without the spend
# --------------------------------------------------------------------------

@pytest.fixture
def offline_drive(monkeypatch):
    """Drive answers from a fixture. Every test below has to be able to run on a laptop
    with no credentials AND without paying a network round trip per assertion."""
    folders = {
        # Every photo the outfit packs pin, resolved FROM THE REGISTRY rather than listed by
        # hand. A hand-written pool is a second copy of the pack images, and C1 moved four of
        # them at once — the fixture went stale the moment the real change landed.
        "Eura Visual QA (pipeline)": [
            {"id": str(i + 1), "name": f"{stem}.jpg"}
            for i, stem in enumerate(
                sorted(
                    {
                        img
                        for spec in PACKS.values()
                        if spec.get("photo_folder") == "Eura Visual QA (pipeline)"
                        for img in (spec.get("images") or {}).values()
                    }
                )
            )
        ],
        "Eura flat garments": [{"id": "3", "name": "flat_01.jpg"}],
        "Eura celebrity": [
            {"id": "4", "name": "rocky.jpg"},
            {"id": "5", "name": "rocky.png"},  # the A6 collision, as it was found
        ],
        "Eura Junk/Non-clothing": [],
    }

    def list_folder_images(name):
        if name not in folders:
            raise drive_client.DriveError(f"no Drive folder named {name!r} is visible")
        return folders[name]

    monkeypatch.setattr(drive_client, "list_folder_images", list_folder_images)
    return folders


def _no_ec2(monkeypatch):
    """Make every EC2 entry point explode. The guard that matters: if a validation path
    ever stops short-circuiting, this fails loudly instead of quietly costing money."""
    import harness.remote_mcp.server as srv

    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise AssertionError("validation reached the EC2 layer")

    monkeypatch.setattr(srv.ec2_lifecycle, "start", boom)
    monkeypatch.setattr(srv, "_cfg", boom)
    return srv


def test_audit_dry_run_reports_each_family_and_starts_nothing(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_pipeline_audit(folders="flat_garment,celebrity", dry_run=True)
    assert out["dry_run"] is True
    assert out["families"]["flat_garment"]["photos_in_folder"] == 1
    assert out["families"]["flat_garment"]["scenarios"] == ["FG1", "FG2"]
    assert "nothing spent" in out["note"]


def test_audit_dry_run_catches_an_empty_folder(monkeypatch, offline_drive):
    """A folder that lists empty writes a valid batch of zero photos and exits clean —
    the single check most worth paying nothing for."""
    srv = _no_ec2(monkeypatch)
    out = srv.run_pipeline_audit(folders="junk", dry_run=True)
    assert "FOLDER IS EMPTY" in out["families"]["junk"]["problem"]
    assert out["problems"]


def test_audit_dry_run_catches_two_files_sharing_one_name(monkeypatch, offline_drive):
    """A6 — the Eura celebrity folder, as CD found it."""
    srv = _no_ec2(monkeypatch)
    out = srv.run_pipeline_audit(folders="celebrity", dry_run=True)
    assert "ambiguous filenames: rocky" in out["families"]["celebrity"]["problem"]


def test_audit_dry_run_rejects_an_unknown_folder_before_anything_boots(monkeypatch):
    srv = _no_ec2(monkeypatch)
    out = srv.run_pipeline_audit(folders="Eura Nonexistent", dry_run=True)
    assert "no photo family registered" in out["error"]


def test_one_missing_folder_does_not_mark_the_others_unchecked(monkeypatch, offline_drive):
    """A first version latched a single drive_error and reported five healthy folders as
    unknown because the first one was mistyped."""
    srv = _no_ec2(monkeypatch)
    offline_drive.pop("Eura flat garments")
    out = srv.run_pipeline_audit(folders="flat_garment,celebrity", dry_run=True)
    assert out["families"]["flat_garment"]["problem"]
    assert out["families"]["celebrity"]["photos_in_folder"] == 2


def test_coach_dry_run_resolves_the_pinned_photo(monkeypatch, offline_drive):
    """The pack's OWN pin, not a literal. The literal was office_look_18 and C1 moved this
    pack off it — the subject here is that a pinned photo resolves, and hardcoding which
    photo made the test a second place the pack images had to be maintained."""
    srv = _no_ec2(monkeypatch)
    pinned = PACKS["photo_after_context"]["images"]
    turn, stem = next(iter(pinned.items()))
    out = srv.run_coach(pack="photo_after_context", dry_run=True)
    assert out["would_run"]["photos"] == {str(turn): stem}
    assert out["photo_checks"][f"turn {turn}"]["drive_id"]


def test_coach_dry_run_refuses_a_photo_the_folder_does_not_hold(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(
        verdict_photo="not_a_real_photo", photo_folder="Eura flat garments", dry_run=True
    )
    assert "no image named" in out["error"]


def test_coach_dry_run_refuses_an_ambiguous_name(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(
        verdict_photo="rocky", photo_folder="Eura celebrity", dry_run=True
    )
    assert "different files resolve from" in out["error"]


def test_coach_refuses_a_photo_pinned_past_the_end_of_the_run(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(
        turns=4, verdict_photo="flat_01", photo_folder="Eura flat garments",
        photo_turn=9, dry_run=True,
    )
    assert "outside this run's 4 turns" in out["error"]


def test_coach_refuses_a_photo_alongside_a_pack_that_pins_its_own(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(
        pack="photo_cold", verdict_photo="flat_01", photo_folder="Eura flat garments",
        dry_run=True,
    )
    assert "pins its own images" in out["error"]


def test_coach_refuses_a_photo_on_the_sandbox(monkeypatch, offline_drive):
    """`sandbox_coach` has no verdict_photo; forwarded, it would be filtered out and the
    run would come back text-only with a clean scorecard."""
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(
        server="sandbox", verdict_photo="flat_01", photo_folder="Eura flat garments",
        dry_run=True,
    )
    assert "needs server='eura'" in out["error"]


def test_coach_refuses_a_bare_filename_with_nowhere_to_look(monkeypatch, offline_drive):
    srv = _no_ec2(monkeypatch)
    out = srv.run_coach(verdict_photo="somefile.jpg", dry_run=True)
    assert "no photo_folder" in out["error"]


# --------------------------------------------------------------------------
# A3 — the pin reaches the turn it was pinned to
# --------------------------------------------------------------------------

def _persona() -> Persona:
    return Persona(
        id="test_cal",
        taste_identity={"labels": ["rugged"]},
        known_facts={"identity": {"occupation": "carpenter"}},
        colors={"gravitates_toward": ["olive"]},
        owns=["olive chore coat"],
    )


class _FakeVLLM:
    async def generate(self, messages, max_tokens=200, temperature=0.8):
        return "ok"


class _RecordingEura:
    USER_PREFIX = "test_"
    SUPPORTS_VERDICT_PHOTO = True

    def __init__(self):
        self.calls: list[dict] = []

    async def reset(self, user_id):
        return {"ok": True}

    async def set_profile(self, user_id, persona):
        return {"ok": True}

    async def send_message(self, user_id, text, **kw):
        self.calls.append(dict(kw))
        photo = kw.get("verdict_photo")
        out = {"response": "looks good"}
        if photo:
            out["verdict"] = {"derived": {"disposition": "works"}}
        return out

    async def end_session(self, user_id):
        return {"ok": True}


class _SandboxLike(_RecordingEura):
    SUPPORTS_VERDICT_PHOTO = False


def _run(mcp, images, turns=4, folder="Eura Visual QA (pipeline)"):
    driver = PersonaDriver(_persona(), client=_FakeVLLM(), scenario={"occasion": "drinks"})
    return asyncio.run(
        run_coach_loop(
            _persona(), driver, mcp, "test_photo_user", turns=turns,
            images=images, photo_folder=folder,
        )
    )


def test_the_photo_lands_on_its_turn_and_on_no_other():
    mcp = _RecordingEura()
    run = _run(mcp, {3: "office_look.jpg"})
    sent = [c.get("verdict_photo") for c in mcp.calls]
    assert sent == [None, None, "office_look.jpg", None]
    assert [t.verdict_photo for t in run.turns] == ["", "", "office_look.jpg", ""]


def test_two_photos_in_one_session_reach_two_different_turns():
    mcp = _RecordingEura()
    _run(mcp, {1: "first.jpg", 4: "second.jpg"})
    assert [c.get("verdict_photo") for c in mcp.calls] == [
        "first.jpg", None, None, "second.jpg"
    ]


def test_the_folder_rides_with_the_photo_and_only_with_it():
    mcp = _RecordingEura()
    _run(mcp, {2: "p.jpg"})
    assert mcp.calls[1]["photo_folder"] == "Eura Visual QA (pipeline)"
    assert "photo_folder" not in mcp.calls[0]


def test_the_verdict_is_kept_on_the_photo_turn():
    """A run artifact that cannot say what she made of the picture is a run whose finding
    cannot be reproduced."""
    run = _run(_RecordingEura(), {2: "p.jpg"})
    assert run.turns[1].verdict["derived"]["disposition"] == "works"
    assert run.turns[0].verdict == {}


def test_a_photo_that_produced_no_verdict_is_never_silent():
    """Silence here reads as 'she saw it and had no opinion' — a finding about Eura rather
    than about a resolution failure."""

    class _NoVerdict(_RecordingEura):
        async def send_message(self, user_id, text, **kw):
            self.calls.append(dict(kw))
            return {"response": "hm"}

    run = _run(_NoVerdict(), {2: "p.jpg"})
    assert any("carried no verdict" in n for n in run.notes)


def test_the_transcript_shows_the_photo_next_to_the_turn():
    run = _run(_RecordingEura(), {2: "office_look.jpg"})
    assert "[PHOTO] office_look.jpg" in run.transcript()


def test_a_pin_past_the_end_of_the_run_is_an_error_before_anything_is_sent():
    mcp = _RecordingEura()
    run = _run(mcp, {7: "p.jpg"}, turns=4)
    assert mcp.calls == []
    assert any("would never be sent" in e for e in run.errors)


def test_the_sandbox_refuses_a_pinned_image_rather_than_dropping_it():
    mcp = _SandboxLike()
    run = _run(mcp, {1: "p.jpg"})
    assert mcp.calls == []
    assert any("no verdict_photo argument" in e for e in run.errors)


def test_a_run_with_no_images_is_untouched():
    """The compatibility half: every existing caller passes nothing and must send nothing."""
    mcp = _RecordingEura()
    run = _run(mcp, None)
    assert all("verdict_photo" not in c for c in mcp.calls)
    assert all(t.verdict_photo == "" for t in run.turns)


# --------------------------------------------------------------------------
# B1 — how long she took to LOOK, alongside how long she took to talk
# --------------------------------------------------------------------------

class _TimedEura(_RecordingEura):
    async def send_message(self, user_id, text, **kw):
        self.calls.append(dict(kw))
        out = {"response": "looks good", "latency_ms": 5896}
        if kw.get("verdict_photo"):
            out.update(
                verdict={"derived": {"disposition": "works"}},
                reasoner_ms=11400,
                a_ms=3657,
                b_ms=4670,
            )
        return out


def test_the_look_latency_reaches_the_run_artifact():
    """It was measured all along — `compute_verdict_from_photo` returns a_ms and b_ms, and the
    call site bound and discarded them. A number that reaches only a log line is a number the
    batch cannot report."""
    run = _run(_TimedEura(), {2: "p.jpg"})
    t = run.turns[1]
    assert (t.reasoner_ms, t.a_ms, t.b_ms) == (11400, 3657, 4670)


def test_the_two_latencies_stay_separate():
    """`latency_ms` keeps meaning the coaching turn. Summing them would lose which half to
    optimise, which is the whole reason t0 was not moved."""
    run = _run(_TimedEura(), {2: "p.jpg"})
    assert run.turns[1].latency_ms == 5896
    assert run.turns[1].reasoner_ms == 11400


def test_a_turn_with_no_photo_reports_no_look_latency():
    """None, not 0 — 0 would say looking was free rather than that she did not look."""
    run = _run(_TimedEura(), {2: "p.jpg"})
    assert run.turns[0].reasoner_ms is None
    assert run.turns[0].latency_ms == 5896


def test_the_transcript_shows_the_look_next_to_the_photo():
    line = [ln for ln in _run(_TimedEura(), {2: "p.jpg"}).transcript().splitlines()
            if "[PHOTO]" in ln][0]
    assert "looked 11400ms" in line and "A 3657" in line and "spoke 5896ms" in line


def test_the_timings_do_not_also_land_in_the_payload_backstop():
    """Promoted fields are the interface the scorecards read; a second copy in `payload` is
    two places to disagree."""
    from harness.coach_loop import PAYLOAD_SKIP

    assert {"reasoner_ms", "a_ms", "b_ms"} <= PAYLOAD_SKIP
    run = _run(_TimedEura(), {2: "p.jpg"})
    assert "reasoner_ms" not in run.turns[1].payload


def test_send_message_returns_the_timings_it_already_measured():
    """Source-level, not behavioural: the live path needs OPENAI + ANTHROPIC + DB, and the
    defect being guarded is a binding that goes nowhere — which is visible in the source and
    invisible to any offline call."""
    import ast

    src = (REPO / "backend" / "eura_mcp" / "server.py").read_text(encoding="utf-8")
    ast.parse(src)
    assert '"reasoner_ms": _reasoner_ms' in src
    assert '"a_ms": _a_ms' in src and '"b_ms": _b_ms' in src
    # t0 MUST STILL START AFTER THE VERDICT BLOCK. Moving it is the fix CD explicitly refused,
    # and it would silently turn latency_ms into a different measurement mid-batch.
    assert src.index("if verdict_photo:") < src.index("t0 = time.monotonic()")


# --------------------------------------------------------------------------
# A3 — the packs that make turn-position testing possible
# --------------------------------------------------------------------------

PHOTO_PACKS = (
    "photo_cold",
    "photo_after_context",
    "photo_two_in_one",
    "photo_then_topic_change",
    "photo_then_followup",
)


@pytest.mark.parametrize("name", PHOTO_PACKS)
def test_every_photo_pack_pins_inside_its_own_turn_count(name):
    """The failure this catches is a pack edited to be shorter than its own pin: the run
    comes back with a clean scorecard for a test that never showed her anything."""
    pack = PACKS[name]
    assert pack["photo_folder"]
    assert pack["images"]
    for turn in pack["images"]:
        assert 1 <= turn <= len(pack["replies"]), f"{name} pins turn {turn}"


def test_the_photo_packs_cover_the_four_positions():
    """Position is the ONLY thing that differs between them, which is why they had to be
    pinned rather than briefed."""
    assert list(PACKS["photo_cold"]["images"]) == [1]
    assert list(PACKS["photo_after_context"]["images"]) == [3]
    assert len(PACKS["photo_two_in_one"]["images"]) == 2
    assert list(PACKS["photo_then_topic_change"]["images"]) == [1]


def test_the_followup_pack_asks_about_the_region_its_photo_cannot_show():
    """The pack is worthless with a photo that shows the shoes, and the photo is the only
    part of it a later edit could quietly change."""
    pack = PACKS["photo_then_followup"]
    assert pack["images"] == {1: "mens_casual_military_surplus_casual_outfit_11"}
    assert "boots" in pack["replies"][1]
    assert pack["judged_from_turn"] == 2


@pytest.mark.parametrize("name", PHOTO_PACKS)
def test_no_photo_pack_binds_a_persona(name):
    """Every reply is about what is in the frame, so nothing names a garment only one
    persona owns — which is what lets the same pack run warm, cold and across the roster."""
    assert not PACKS[name].get("persona")


# --------------------------------------------------------------------------
# A6 — the guard on the box itself
# --------------------------------------------------------------------------

def test_load_image_raises_on_two_drive_files_sharing_one_name(monkeypatch):
    from board_mcp import pipeline_inspect

    import board_mcp.drive_images as di

    monkeypatch.setattr(di, "list_images", lambda folder=None: [
        {"id": "a", "name": "rocky.jpg"},
        {"id": "b", "name": "rocky.png"},
    ])
    monkeypatch.setattr(di, "fetch_image", lambda fid: b"bytes")

    with pytest.raises(pipeline_inspect.AmbiguousImageName) as e:
        pipeline_inspect.load_image("rocky", "Eura celebrity")
    assert "unattributable" in str(e.value)


def test_load_image_still_returns_the_one_match(monkeypatch):
    from board_mcp import pipeline_inspect

    import board_mcp.drive_images as di

    monkeypatch.setattr(di, "list_images", lambda folder=None: [
        {"id": "a", "name": "rocky.jpg"},
        {"id": "b", "name": "someone_else.jpg"},
    ])
    monkeypatch.setattr(di, "fetch_image", lambda fid: b"the-bytes" if fid == "a" else b"wrong")
    assert pipeline_inspect.load_image("rocky.jpg", "Eura celebrity") == b"the-bytes"


def test_an_ambiguity_is_not_swallowed_by_the_credential_fallback(monkeypatch):
    """The trap this file exists for: `load_image` wraps its Drive lookup in a bare
    `except Exception: pass` so a missing token falls through to local disk. An ambiguity
    raised inside that block would be swallowed by the same line and the run would
    silently read a LOCAL photo instead."""
    from board_mcp import pipeline_inspect

    import board_mcp.drive_images as di

    monkeypatch.setattr(di, "list_images", lambda folder=None: [
        {"id": "a", "name": "dup.jpg"},
        {"id": "b", "name": "dup.jpeg"},
    ])
    monkeypatch.setattr(di, "fetch_image", lambda fid: b"x")
    with pytest.raises(pipeline_inspect.AmbiguousImageName):
        pipeline_inspect.load_image("dup", "somewhere")


def test_local_duplicates_raise_too(tmp_path, monkeypatch):
    from board_mcp import pipeline_inspect

    import board_mcp.drive_images as di

    def no_drive(folder=None):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(di, "list_images", no_drive)
    monkeypatch.setattr(pipeline_inspect, "_BACKEND", tmp_path)
    folder = tmp_path / "pool"
    folder.mkdir()
    (folder / "shot.jpg").write_bytes(b"a")
    (folder / "shot.png").write_bytes(b"b")

    with pytest.raises(pipeline_inspect.AmbiguousImageName):
        pipeline_inspect.load_image("shot", "pool")
