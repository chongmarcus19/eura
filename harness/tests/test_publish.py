"""Whether a finished run can be read after the box powers itself off.

The failure this covers is silent and expensive: a run completes, prints a
scorecard to a log in /tmp, and the watchdog stops the box 15 minutes later.
Nothing errored, nothing was reported — but `list_runs` shows no such run and
reading it means booting the instance again. That is the state coach, mart,
review and onboarding runs were all in until `harness.publish` existed.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness import publish  # noqa: E402
from harness.drive_uploader.auth import DriveNotConfigured, DriveUploadError  # noqa: E402
from harness.drive_uploader.uploader import UploadResult  # noqa: E402

HARNESS = REPO / "harness"


@pytest.fixture
def drive(monkeypatch):
    """A fake Drive that records instead of uploading.

    Patched on `harness.drive_uploader`, not on `publish`, because publish_run
    imports the names at CALL time — which is itself deliberate: the Google
    client is a heavy import a dry run must not pay for.
    """
    calls: dict = {"uploads": [], "index": []}

    def _upload(run_dir, scenario_id, filenames=None, **kw):
        present = [f for f in (filenames or ()) if (Path(run_dir) / f).exists()]
        calls["uploads"].append({"run_dir": Path(run_dir), "scenario_id": scenario_id,
                                 "filenames": filenames, "uploaded": present})
        return UploadResult(folder_id="fid", folder_url="https://drive/fid", uploaded=present)

    def _index(run_dir, scenario_id, drive_url, extra=None, **kw):
        calls["index"].append({"run_dir": Path(run_dir), "scenario_id": scenario_id,
                               "drive_url": drive_url, "extra": extra})
        return Path("/tmp/runs.jsonl")

    import harness.drive_uploader as du

    monkeypatch.setattr(du, "upload_run", _upload)
    monkeypatch.setattr(du, "append_run_index", _index)
    return calls


# --- does the right SET of files reach Drive -------------------------------

# Which sources write the artifacts for each kind. `onboarding` is absent on
# purpose: it writes no run dir at all, its result is what it prints, and
# `publish._publish_log` is what manufactures the one file in its set.
_WRITERS = {
    "scenario": ("orchestrator.py", "transcript.py"),
    "coach": ("coach_drive.py",),
    "mart": ("mart_drive.py",),
    "review": ("review_drive.py",),
}


@pytest.mark.parametrize("kind,sources", sorted(_WRITERS.items()))
def test_every_file_a_driver_writes_is_uploaded(kind, sources):
    """Derived from the drivers, not hardcoded, so a driver that starts writing a
    new artifact fails HERE instead of quietly leaving it on the box.

    The uploader skips files that do not exist, which is what makes a wrong set
    silent: the Drive folder is created either way and simply comes up short.
    """
    written = set()
    for src in sources:
        written |= set(re.findall(r'run_dir / "([^"]+)"',
                                  (HARNESS / src).read_text(encoding="utf-8")))
    assert written, f"no artifact writes found in {sources} — the regex or the driver moved"
    missing = written - set(publish.RUN_FILES[kind])
    assert not missing, f"{kind} writes {sorted(missing)} but never uploads them"


def test_an_unknown_kind_is_refused_rather_than_uploading_nothing(tmp_path, drive):
    """Falling back to a default set would create an empty folder and report
    success — the exact silence this module exists to end."""
    with pytest.raises(KeyError):
        publish.publish_run(tmp_path, "whatever", kind="not_a_kind")


# --- a Drive problem must never cost the run -------------------------------

def test_missing_credentials_skip_the_upload_but_still_index_the_run(tmp_path, monkeypatch, drive):
    import harness.drive_uploader as du

    def _boom(**kw):
        raise DriveNotConfigured("no GOOGLE_OAUTH_REFRESH_TOKEN")

    monkeypatch.setattr(du, "upload_run", _boom)

    url, note = publish.publish_run(tmp_path, "coach_jordan_cold", kind="coach", log=lambda m: None)

    assert url is None and "skipped" in note
    assert drive["index"], "the local index is the record of last resort — write it anyway"
    assert drive["index"][0]["extra"]["kind"] == "coach"


def test_a_drive_failure_is_reported_not_raised(tmp_path, monkeypatch, drive):
    """The artifacts are already on disk by this point. Raising here would turn a
    finished run into a crashed one over a network blip."""
    import harness.drive_uploader as du

    def _boom(**kw):
        raise DriveUploadError("token expired")

    monkeypatch.setattr(du, "upload_run", _boom)
    (tmp_path / "run.json").write_text("{}")

    url, note = publish.publish_run(tmp_path, "mart_jordan_cold", kind="mart", log=lambda m: None)
    assert url is None and "failed" in note


def test_a_run_that_wrote_nothing_leaves_no_empty_folder_behind(tmp_path, drive):
    """Publishing now runs from a `finally`, so a run that died before writing
    anything reaches it too. Creating the folder regardless would fill Drive with
    empty runs that read as 'this produced nothing' — index it instead, and let
    the log publish be what lands for a dead run."""
    url, note = publish.publish_run(tmp_path, "coach_jordan_cold", kind="coach", log=lambda m: None)

    assert url is None
    assert note and "none of" in note
    assert not drive["uploads"], "no Drive call at all — not even to make the folder"
    assert drive["index"], "the run still happened; the index is what records that"


def test_only_the_kinds_own_files_are_uploaded(tmp_path, drive):
    (tmp_path / "scorecard.json").write_text("{}")
    (tmp_path / "run.json").write_text("{}")
    (tmp_path / "notes.txt").write_text("scratch")

    publish.publish_run(tmp_path, "mart_jordan_cold", kind="mart", log=lambda m: None)

    assert set(drive["uploads"][0]["uploaded"]) == {"scorecard.json", "run.json"}


# --- the onboarding log ----------------------------------------------------

def test_a_log_is_published_under_the_run_id_the_trigger_handed_back(tmp_path, monkeypatch, drive):
    """`get_transcript(run_id, 'run.log')` has to find it without a second lookup,
    so the Drive folder is named for the handle rather than a fresh timestamp."""
    monkeypatch.setattr(publish, "RUNS_DIR", tmp_path / "runs")
    log_path = tmp_path / "run_onboarding-smoke_jordan-ab12cd34.log"
    log_path.write_text("scorecard: 11/13\n", encoding="utf-8")

    rc = publish._publish_log(log_path, "onboarding-smoke_jordan-ab12cd34", "onboarding",
                              log=lambda m: None)

    assert rc == 0
    run_dir = tmp_path / "runs" / "onboarding-smoke_jordan-ab12cd34"
    assert (run_dir / "run.log").read_text(encoding="utf-8") == "scorecard: 11/13\n"
    assert drive["uploads"][0]["uploaded"] == ["run.log"]


def test_a_missing_log_reports_instead_of_creating_an_empty_folder(tmp_path, monkeypatch, drive):
    monkeypatch.setattr(publish, "RUNS_DIR", tmp_path / "runs")
    rc = publish._publish_log(tmp_path / "gone.log", "onboarding-x", "onboarding",
                              log=lambda m: None)
    assert rc == 1
    assert not drive["uploads"]


def test_the_log_is_copied_out_of_tmp_which_the_box_wipes_on_shutdown(tmp_path, monkeypatch, drive):
    """The point of the copy: /tmp does not survive the power-off, so the log has
    to land under harness/runs before the upload rather than be read from where
    it sits."""
    monkeypatch.setattr(publish, "RUNS_DIR", tmp_path / "runs")
    log_path = tmp_path / "run.log"
    log_path.write_text("x", encoding="utf-8")
    publish._publish_log(log_path, "onboarding-y", "onboarding", log=lambda m: None)

    assert drive["uploads"][0]["run_dir"] == tmp_path / "runs" / "onboarding-y"
    assert drive["index"][0]["extra"]["log_path"] == str(log_path)


# --- a run that DIED is the one whose record has to leave the box ----------

def test_the_log_publish_adds_only_the_log_to_a_folder_that_already_has_artifacts(tmp_path, monkeypatch, drive):
    """Drive lets two files share a name in one folder, so re-publishing the whole
    set to add one late file would leave two of every artifact rather than
    replacing them."""
    monkeypatch.setattr(publish, "RUNS_DIR", tmp_path / "runs")
    run_dir = tmp_path / "runs" / "coach-smoke_jordan-warm-ab12"
    run_dir.mkdir(parents=True)
    for name in ("transcript.md", "scorecard.json", "run.json"):
        (run_dir / name).write_text("already published")
    log_path = tmp_path / "run.log"
    log_path.write_text("the whole run", encoding="utf-8")

    publish._publish_log(log_path, "coach-smoke_jordan-warm-ab12", "coach", log=lambda m: None)

    assert drive["uploads"][0]["uploaded"] == ["run.log"]


def test_a_coach_run_that_dies_before_it_writes_anything_still_publishes(tmp_path, monkeypatch):
    """The publish is in a `finally` for exactly this: an MCP that will not spawn
    used to leave no trace anywhere but a /tmp log the box then wiped."""
    from harness import coach_drive

    published: list = []
    monkeypatch.setattr(coach_drive, "publish_run", lambda *a, **k: published.append((a, k)))

    class DeadMCP:
        async def spawn(self):
            raise RuntimeError("MCP would not start")

    monkeypatch.setattr(coach_drive, "SERVERS", {"eura": lambda **kw: DeadMCP()})

    with pytest.raises(RuntimeError):
        asyncio.run(coach_drive.drive("smoke_jordan", 2, False, "eura", False, tmp_path,
                                      None, "", "", "", None, scripted_persona=True))

    assert published, "a dead run must still be published"
    assert published[0][1]["kind"] == "coach"


def test_a_mart_run_that_dies_before_it_writes_anything_still_publishes(tmp_path, monkeypatch):
    from harness import mart_drive

    published: list = []
    monkeypatch.setattr(mart_drive, "publish_run", lambda *a, **k: published.append((a, k)))
    monkeypatch.setattr(mart_drive, "VLLMClient", mart_drive._ScriptedVLLM)

    class DeadMart:
        async def spawn(self):
            raise RuntimeError("mart MCP would not start")

    monkeypatch.setattr(mart_drive, "MartMCP", DeadMart)

    with pytest.raises(RuntimeError):
        asyncio.run(mart_drive.drive("smoke_jordan", 2, "cold", False, tmp_path, None))

    assert published, "a dead run must still be published"
    assert published[0][1]["kind"] == "mart"


def test_a_run_id_from_the_caller_names_the_run_dir(tmp_path, monkeypatch):
    """One name for the handle, the run dir and the Drive folder — otherwise the
    log (published under the handle) and the artifacts (published under a stamp)
    land in two folders for one run."""
    from harness import coach_drive

    seen: list = []
    monkeypatch.setattr(coach_drive, "publish_run", lambda run_dir, *a, **k: seen.append(run_dir))

    class DeadMCP:
        async def spawn(self):
            raise RuntimeError("stop here — the run dir is already named")

    monkeypatch.setattr(coach_drive, "SERVERS", {"eura": lambda **kw: DeadMCP()})

    with pytest.raises(RuntimeError):
        asyncio.run(coach_drive.drive("smoke_jordan", 2, False, "eura", False, tmp_path,
                                      None, "", "", "", None, scripted_persona=True,
                                      run_id="coach-smoke_jordan-warm-ab12"))

    assert seen[0].name == "coach-smoke_jordan-warm-ab12"


def test_a_review_run_that_dies_still_publishes(tmp_path, monkeypatch):
    """Same `finally` as coach and mart — a review that died before it wrote the
    transcript is still a run someone has to be able to read."""
    from harness import review_drive

    published: list = []
    monkeypatch.setattr(review_drive, "publish_run", lambda *a, **k: published.append((a, k)))

    class DeadBank:
        @classmethod
        def from_drive(cls, folder):
            raise RuntimeError("Drive photo pool unreachable")

    monkeypatch.setattr(review_drive, "PhotoBank", DeadBank)

    with pytest.raises(RuntimeError):
        asyncio.run(review_drive.review_once("test_audit_jordan", turns=2, dry_run=False,
                                             out_dir=tmp_path / "review"))

    assert published, "a dead run must still be published"
    assert published[0][1]["kind"] == "review"


@pytest.mark.parametrize("bad", ["../escape", "nested/id", "..", r"back\slash"])
def test_a_run_id_that_is_not_one_path_segment_is_refused(bad):
    """The run id becomes the DRIVE FOLDER name. A separator would nest the
    artifacts a level down while the log publish, which resolves the id
    independently, wrote a second directory beside them."""
    with pytest.raises(ValueError):
        publish.run_dir_name(bad, "fallback")


def test_an_empty_run_id_falls_back_to_the_stamped_name():
    assert publish.run_dir_name("", "20260819T000000Z_coach_jordan_warm") ==         "20260819T000000Z_coach_jordan_warm"
    assert publish.run_dir_name("coach-jordan-warm-ab12", "unused") == "coach-jordan-warm-ab12"


def test_a_scenario_run_still_publishes_exactly_the_scenario_set(tmp_path, drive):
    """The orchestrator's own copy of this step moved into `publish`. It is the one
    flow that already worked, which makes it the one a refactor breaks quietly."""
    from harness import orchestrator

    for name in ("transcript.md", "raw_turns.json", "persona_system_prompt.txt"):
        (tmp_path / name).write_text("x")
    (tmp_path / "scorecard.json").write_text("{}")  # a coach artifact must not ride along

    url, note = orchestrator._publish_to_drive(tmp_path, "smoke_first_date")

    assert url == "https://drive/fid" and note is None
    assert set(drive["uploads"][0]["uploaded"]) == {
        "transcript.md", "raw_turns.json", "persona_system_prompt.txt"}
    assert drive["index"][0]["extra"]["kind"] == "scenario"
