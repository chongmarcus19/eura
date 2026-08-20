"""What actually gets sent to Drive, one level below `harness.publish`.

`test_publish.py` stops at the `upload_run` boundary, so nothing there would
notice if the per-kind file list were accepted and then ignored — the symptom
being a coach run whose Drive folder holds the scenario set (i.e. nothing) while
every log line says the upload succeeded.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from harness.drive_uploader import uploader  # noqa: E402


class _FakeRequest:
    def __init__(self, sink, body):
        self._sink = sink
        self._body = body

    def execute(self):
        self._sink.append(self._body)
        return {"id": "file-id"}


class _FakeFiles:
    def __init__(self, sink):
        self._sink = sink

    def create(self, body, media_body, fields):
        return _FakeRequest(self._sink, {**body, "mime": media_body.mime})


class _FakeService:
    """Only the two calls `upload_run` makes — a fuller double would just be a
    second implementation of the Google client."""

    def __init__(self):
        self.created: list[dict] = []

    def files(self):
        return _FakeFiles(self.created)


class _FakeMedia:
    def __init__(self, path, mimetype=None, resumable=False):
        self.path = path
        self.mime = mimetype


@pytest.fixture
def svc(monkeypatch):
    """Wire the uploader to a fake Drive, including the client it imports lazily."""
    import types

    fake_http = types.ModuleType("googleapiclient.http")
    fake_http.MediaFileUpload = _FakeMedia
    monkeypatch.setitem(sys.modules, "googleapiclient.http", fake_http)

    service = _FakeService()
    monkeypatch.setattr(uploader, "load_credentials", lambda: object())
    monkeypatch.setattr(uploader, "drive_service", lambda creds: service)
    monkeypatch.setattr(uploader, "ensure_harness_folder", lambda s, p=None: "harness-folder")
    monkeypatch.setattr(uploader, "find_or_create_child",
                        lambda s, name, parent: f"{parent}/{name}")
    return service


def test_the_caller_s_file_list_is_what_gets_uploaded(tmp_path, svc):
    """A coach run must not be uploaded against the scenario set. Ignoring
    `filenames` would report success and leave the folder empty."""
    for name in ("transcript.md", "scorecard.json", "run.json", "raw_turns.json"):
        (tmp_path / name).write_text("{}")

    result = uploader.upload_run(tmp_path, "coach_jordan_cold",
                                 filenames=("transcript.md", "scorecard.json", "run.json"))

    assert result.uploaded == ["transcript.md", "scorecard.json", "run.json"]
    assert [f["name"] for f in svc.created] == ["transcript.md", "scorecard.json", "run.json"]
    assert "raw_turns.json" not in result.uploaded, "a scenario-only artifact leaked into a coach run"


def test_no_file_list_still_means_the_scenario_set(tmp_path, svc):
    """The default is load-bearing: the orchestrator calls through `publish_run`
    without one and has done since before any of the other kinds existed."""
    for name in ("transcript.md", "raw_turns.json", "scorecard.json"):
        (tmp_path / name).write_text("{}")

    result = uploader.upload_run(tmp_path, "smoke_first_date")

    assert result.uploaded == ["transcript.md", "raw_turns.json"]
    assert "scorecard.json" not in result.uploaded


def test_a_file_the_run_never_wrote_is_skipped_not_fatal(tmp_path, svc):
    """A run that errored halfway still has whatever it managed to write, and
    that is exactly the run worth keeping."""
    (tmp_path / "run.json").write_text("{}")

    result = uploader.upload_run(tmp_path, "mart_jordan_cold",
                                 filenames=("scorecard.json", "run.json"))

    assert result.uploaded == ["run.json"]


@pytest.mark.parametrize("name,mime", [
    ("run.json", "application/json"),
    ("transcript.md", "text/markdown"),
    ("run.log", "text/plain"),
    ("persona_system_prompt.txt", "text/plain"),
])
def test_each_artifact_goes_up_as_the_type_drive_should_show_it_as(tmp_path, svc, name, mime):
    """Everything used to be uploaded as JSON or markdown, which is why Drive
    previewed .txt and .log as source text rather than rendering them."""
    (tmp_path / name).write_text("x")

    uploader.upload_run(tmp_path, "whatever", filenames=(name,))

    assert svc.created[0]["mime"] == mime


def test_the_folder_is_named_for_the_run_dir(tmp_path, svc):
    """`get_transcript(run_id)` looks the folder up by that name — a mismatch
    means the run is on Drive and unreachable."""
    run_dir = tmp_path / "coach-smoke_jordan-warm-ab12"
    run_dir.mkdir()
    (run_dir / "run.json").write_text("{}")

    uploader.upload_run(run_dir, "coach_jordan_warm", filenames=("run.json",))

    assert svc.created[0]["parents"] == ["harness-folder/transcripts/coach-smoke_jordan-warm-ab12"]


def test_a_drive_error_surfaces_as_the_packages_own_type(tmp_path, svc, monkeypatch):
    """`publish_run` catches DriveUploadError specifically; a raw HttpError
    escaping here would land in its bare `except` and be reported as an
    unexpected error instead of a failed upload."""
    (tmp_path / "run.json").write_text("{}")

    def _boom(s, name, parent):
        raise RuntimeError("HttpError 403")

    monkeypatch.setattr(uploader, "find_or_create_child", _boom)

    with pytest.raises(uploader.DriveUploadError):
        uploader.upload_run(tmp_path, "whatever", filenames=("run.json",))
