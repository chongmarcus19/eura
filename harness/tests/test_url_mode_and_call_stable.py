"""URL-return mode on the report tool, and scoring THE CALL by verdict not prose.

Two unrelated-looking fixes with the same root: a payload was being moved or
measured in a form that carried no extra information.

  * get_audit_report returned 55-75KB of HTML to a caller that was going to open
    the Drive link anyway — ~15-18K tokens per call, and the "very large reports
    return a pointer" behaviour the description promised never fired because the
    threshold was 200_000 against reports that never reach it.
  * THE CALL is a three-value verdict wrapped in prose. Scored as text, two
    contrasting occasions that legitimately share a verdict flag red. Both red
    flags in audit-9c94daa4 were exactly that, at 0.89 and 0.95.

Not run by CI — CI's pytest job is `working-directory: backend`. From the repo
root:  python -m pytest harness/tests/ -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "skills" / "eura-pipeline-audit" / "scripts"))

import build_report as br  # noqa: E402
from harness.remote_mcp import drive_client  # noqa: E402,I001


# --- call_stable ---------------------------------------------------------

def test_call_reduces_to_its_verdict_token():
    v = {"call": "NO", "because": "the print is wrong for a memorial", "fix": "..."}
    assert br.call_stable(v) == "no"


def test_call_stable_is_case_and_space_insensitive():
    assert br.call_stable({"call": "  Almost "}) == "almost"


def test_call_stable_passes_through_non_dicts():
    assert br.call_stable("almost") == "almost"
    assert br.call_stable(None) is None


def test_call_stable_leaves_a_failed_stage_alone():
    """A failure sentinel must still reach stage_failed(), not be flattened."""
    failed = {"error": "boom", "_stage_failed": True}
    assert br.call_stable(failed) is failed
    assert br.stage_failed(br.call_stable(failed)) is True


def test_identical_verdicts_with_different_prose_now_score_identical():
    """The false red, from the real run: same verdict, different wording."""
    a = {"call": "NO", "because": "a saturated floral maxi is wrong for a six hour flight"}
    b = {"call": "NO", "because": "the print reads too loud for dinner after landing"}
    assert br.similarity(a, b) < 0.9, "precondition: raw prose does NOT look identical"
    assert br.similarity(br.call_stable(a), br.call_stable(b)) == 1.0


def test_a_verdict_that_actually_moves_is_still_differentiated():
    """The signal we refused to delete: ALMOST -> YES must read as a change."""
    a = {"call": "ALMOST", "because": "..."}
    b = {"call": "YES", "because": "..."}
    sim = br.similarity(br.call_stable(a), br.call_stable(b))
    assert br.grade(sim, "differ")[0] == "ok"


def test_a_verdict_that_never_moves_is_still_flagged():
    """A CALL that ignores a contrasting occasion pair is a real finding."""
    a = {"call": "NO", "because": "x"}
    b = {"call": "NO", "because": "y"}
    sim = br.similarity(br.call_stable(a), br.call_stable(b))
    assert br.grade(sim, "differ")[0] == "bad"


# --- the inline threshold ------------------------------------------------

def test_threshold_is_below_a_real_report_size():
    """55-75KB is what a 3-photo run produces. 200_000 never fired."""
    assert drive_client._MAX_INLINE == 30_000
    assert drive_client._MAX_INLINE < 55_000


def test_bad_format_is_rejected_not_silently_defaulted():
    with pytest.raises(drive_client.DriveError, match="fmt must be"):
        drive_client.get_audit_report(fmt="pdf")


def test_inline_forces_the_body_past_the_threshold(monkeypatch):
    """The escape hatch. Drive renders .html as SOURCE, so the pointer can say
    which report ran but never what it says — rendering one requires the body."""
    svc = _patch(monkeypatch, _Svc(size=74_845))

    class _DL:
        def __init__(self, buf, req):
            self._buf = buf

        def next_chunk(self):
            self._buf.write(b"<html>the whole report</html>")
            return None, True

    monkeypatch.setitem(sys.modules, "googleapiclient.http",
                        type(sys)("googleapiclient.http"))
    sys.modules["googleapiclient.http"].MediaIoBaseDownload = _DL

    out = drive_client.get_audit_report(fmt="inline")
    assert isinstance(out, str), "inline must never return a pointer"
    assert "the whole report" in out
    assert svc.downloaded is True


def test_inline_does_not_change_the_other_two_modes(monkeypatch):
    """Adding an escape hatch must not move the default off the cheap path."""
    _patch(monkeypatch, _Svc(size=74_845))
    assert isinstance(drive_client.get_audit_report(fmt="url"), dict)
    assert isinstance(drive_client.get_audit_report(fmt="html"), dict)


class _Svc:
    """Minimal Drive stub: folder lookup, then file lookup."""

    def __init__(self, size, link="https://drive.google.com/file/d/FID/view?usp=drivesdk"):
        self._size, self._link = size, link
        self.downloaded = False

    def files(self):
        return self

    def list(self, **kw):
        self._fields = kw.get("fields", "")
        self._q = kw.get("q", "")
        return self

    def execute(self):
        if "folder" in self._q:
            return {"files": [{"id": "FOLDER"}]}
        return {"files": [{"id": "FID", "name": "audit_2026-08-17.html",
                           "size": str(self._size), "createdTime": "t",
                           "webViewLink": self._link}]}

    def get_media(self, fileId=None):
        self.downloaded = True
        return object()


def _patch(monkeypatch, svc):
    monkeypatch.setattr(drive_client, "_service", lambda: svc)
    return svc


def test_url_mode_returns_the_pointer_and_never_downloads(monkeypatch):
    svc = _patch(monkeypatch, _Svc(size=70_000))
    out = drive_client.get_audit_report(fmt="url")
    assert out == {
        "url": "https://drive.google.com/file/d/FID/view?usp=drivesdk",
        "drive_file_id": "FID",
        "filename": "audit_2026-08-17.html",
        "size_bytes": 70_000,
    }
    assert svc.downloaded is False, "url mode must not move the body"


def test_html_mode_auto_switches_when_oversized(monkeypatch):
    svc = _patch(monkeypatch, _Svc(size=70_000))
    out = drive_client.get_audit_report(fmt="html")
    assert isinstance(out, dict)
    assert out["url"].startswith("https://drive.google.com/")
    assert svc.downloaded is False


def test_the_url_is_drives_own_webviewlink_not_a_hand_built_one(monkeypatch):
    """Wahab's requirement: it has to be clickable straight from chat."""
    link = "https://drive.google.com/file/d/FID/view?usp=drivesdk"
    _patch(monkeypatch, _Svc(size=70_000, link=link))
    assert drive_client.get_audit_report(fmt="url")["url"] == link


def test_webviewlink_is_actually_requested_from_drive(monkeypatch):
    svc = _patch(monkeypatch, _Svc(size=70_000))
    drive_client.get_audit_report(fmt="url")
    assert "webViewLink" in svc._fields, "must ask Drive for the canonical link"


def test_a_small_report_still_inlines(monkeypatch):
    """The flip must not break the small-report path."""
    svc = _patch(monkeypatch, _Svc(size=1_000))

    class _DL:
        def __init__(self, buf, req):
            self._buf = buf

        def next_chunk(self):
            self._buf.write(b"<html>tiny</html>")
            return None, True

    monkeypatch.setitem(sys.modules, "googleapiclient.http",
                        type(sys)("googleapiclient.http"))
    sys.modules["googleapiclient.http"].MediaIoBaseDownload = _DL
    out = drive_client.get_audit_report(fmt="html")
    assert isinstance(out, str) and "tiny" in out
    assert svc.downloaded is True
