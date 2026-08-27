"""A5 — pulling ONE photo family out of a multi-family audit.

WHY THIS PATH EXISTS. The 2026-08-27 audit is 655 KB across seven photo families, and
every finding the camera round holds came from ONE of them: clean outfit-on-body photos.
Flat garments, single items held up, product screenshots, celebrity photos, junk with no
clothing and degraded captures were all untested — and a 655 KB report cannot be read
through any chat interface, so "read the audit" was blocked on being able to pull a
family at a time.

IT REBUILDS FROM THE RUN DOC, IT DOES NOT SLICE THE HTML. `build_report.py` has no
concept of families, so slicing its output would mean parsing generated markup back into
cells; `run_<date>.json` already carries `family` on every photo and is uploaded to Drive
beside the report. And it shells out to the VERBATIM builder rather than growing a second
one — a second report builder under pipeline_audit/ once drifted a whole enhancement
round behind while every EC2 batch ran the stale one.

The Drive service is faked. What is under test is the slice, the family resolution and
the builder hand-off; Drive's own behaviour is not this file's business.
"""

from __future__ import annotations

import json

import pytest

from harness.pipeline_audit import families as families_mod
from harness.remote_mcp import drive_client as dc


def _cell(sid: str, said: str) -> dict:
    return {
        "id": sid, "occasion": None, "weather": "mild", "said": said,
        "observation": {"garments": [f"a garment for {sid}"]},
        "read": f"the read for {sid}", "room": f"the room for {sid}",
        "needs_clarification": False,
        "personas": {"test_audit_jordan": {"taste": f"taste {sid}", "call": f"call {sid}",
                                           "coaching": f"coaching {sid}"}},
    }


def _run_doc() -> dict:
    return {
        "date": "2026-08-27",
        "personas": ["test_audit_jordan"],
        "families": ["outfit_control", "flat_garment"],
        "photos": [
            {"filename": "mens_casual_office_look_18.jpg", "category": "mens_casual",
             "family": "outfit_control", "folder": "Eura Visual QA (pipeline)",
             "scenarios": [_cell("M1", "how does this look"), _cell("M2", "too casual?")]},
            {"filename": "flat_garment_03.jpg", "category": "flat",
             "family": "flat_garment", "folder": families_mod.folder_of("flat_garment"),
             "scenarios": [_cell("F1", "what is this"), _cell("F2", "what goes with it")]},
        ],
    }


class _FakeFiles:
    def __init__(self, payload: bytes, name: str = "run_2026-08-27.json"):
        self.payload, self.name = payload, name
        self.queries: list[str] = []

    def list(self, **kw):
        self.queries.append(kw.get("q", ""))
        q = kw.get("q", "")
        if "application/vnd.google-apps.folder" in q:
            return _Exec({"files": [{"id": "folder-id"}]})
        return _Exec({"files": [{"id": "doc-id", "name": self.name,
                                 "size": str(len(self.payload)), "createdTime": "2026-08-27T00:00:00Z",
                                 "webViewLink": "https://drive.example/doc"}]})

    def get_media(self, fileId):  # noqa: N803 — Drive's own parameter name
        return fileId


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class _FakeSvc:
    def __init__(self, files):
        self._files = files

    def files(self):
        return self._files


@pytest.fixture
def drive(monkeypatch):
    files = _FakeFiles(json.dumps(_run_doc()).encode())
    monkeypatch.setattr(dc, "_service", lambda: _FakeSvc(files))
    monkeypatch.setattr(dc, "_download", lambda svc, fid: files.payload)
    return files


class TestTheSlice:
    def test_it_returns_only_the_named_family(self, drive):
        out = dc.get_audit_report(fmt="family", family="flat_garment")
        assert out["family"] == "flat_garment"
        assert out["photos"] == 1
        assert out["cells"] == 2

    def test_the_html_carries_that_family_and_not_the_other(self, drive):
        """The point of the whole path: the control arm's photos must not be in it."""
        out = dc.get_audit_report(fmt="family", family="flat_garment")
        assert "flat_garment_03" in out["html"]
        assert "mens_casual_office_look_18" not in out["html"]

    def test_the_body_is_returned_rather_than_a_pointer(self, drive):
        """A pointer to a slice would reproduce exactly the problem the slice solves."""
        out = dc.get_audit_report(fmt="family", family="flat_garment")
        assert out["html"].strip().startswith("<")
        assert out["size_bytes"] > 0

    def test_it_says_which_run_doc_it_read(self, drive):
        """A finding attributed to no run is a finding nobody can reproduce."""
        assert dc.get_audit_report(fmt="family", family="flat_garment")["source"] == "run_2026-08-27.json"

    def test_it_carries_the_folder_and_the_what_from_the_registry(self, drive):
        out = dc.get_audit_report(fmt="family", family="flat_garment")
        assert out["folder"] == families_mod.folder_of("flat_garment")
        assert out["what"]


class TestFamilyResolution:
    def test_a_drive_folder_name_resolves_like_an_id(self, drive):
        out = dc.get_audit_report(fmt="family", family=families_mod.folder_of("flat_garment"))
        assert out["family"] == "flat_garment"

    def test_an_unknown_family_is_an_error_and_never_the_control_arm(self, drive):
        """Silently returning the outfit photos would look plausible and say nothing new —
        that is the ONE family already read, so a typo would produce a confident non-finding."""
        with pytest.raises(dc.DriveError) as e:
            dc.get_audit_report(fmt="family", family="flat_garmnet")
        assert "known families" in str(e.value)

    def test_a_family_with_no_photos_in_this_run_says_what_the_run_holds(self, drive):
        with pytest.raises(dc.DriveError) as e:
            dc.get_audit_report(fmt="family", family="junk")
        msg = str(e.value)
        assert "flat_garment" in msg and "outfit_control" in msg

    def test_a_run_predating_the_registry_fails_loudly(self, monkeypatch):
        """Photos with no `family` key slice to zero cells. A report of zero cells that
        exits clean is the same silent-corruption shape `run.py` refuses an empty pool for."""
        doc = _run_doc()
        for p in doc["photos"]:
            p.pop("family")
        files = _FakeFiles(json.dumps(doc).encode())
        monkeypatch.setattr(dc, "_service", lambda: _FakeSvc(files))
        monkeypatch.setattr(dc, "_download", lambda svc, fid: files.payload)
        with pytest.raises(dc.DriveError):
            dc.get_audit_report(fmt="family", family="flat_garment")


class TestTheGuards:
    def test_family_needs_a_family(self, drive):
        with pytest.raises(dc.DriveError, match="needs a family"):
            dc.get_audit_report(fmt="family")

    def test_family_is_refused_on_the_other_formats(self, drive):
        """Silently ignoring it would return the WHOLE report to a caller who asked for
        one family — the exact failure this path exists to prevent, wearing a fmt."""
        with pytest.raises(dc.DriveError, match="only applies"):
            dc.get_audit_report(fmt="html", family="flat_garment")

    def test_an_unknown_fmt_still_names_the_valid_ones(self, drive):
        with pytest.raises(dc.DriveError, match="'family'"):
            dc.get_audit_report(fmt="nope")

    def test_a_run_doc_that_is_not_json_says_so(self, monkeypatch):
        files = _FakeFiles(b"<html>not a run doc</html>")
        monkeypatch.setattr(dc, "_service", lambda: _FakeSvc(files))
        monkeypatch.setattr(dc, "_download", lambda svc, fid: files.payload)
        with pytest.raises(dc.DriveError, match="not valid JSON"):
            dc.get_audit_report(fmt="family", family="flat_garment")


class TestTheMcpToolReadsTheRunDocNotTheReport:
    def test_the_date_names_the_run_doc_on_the_family_path(self, monkeypatch):
        """`audit_<date>.html` is the report; the family slice never reads it. Passing the
        HTML name here would have looked for a run doc that does not exist under that name
        and failed on a file that was sitting right there."""
        seen = {}

        def _fake(name=None, fmt="html", family=None):
            seen.update(name=name, fmt=fmt, family=family)
            return {"family": family}

        from harness.remote_mcp import server

        monkeypatch.setattr(server.drive_client, "get_audit_report", _fake)
        server.get_audit_report(date="2026-08-27", format="family", family="junk")
        assert seen == {"name": "run_2026-08-27.json", "fmt": "family", "family": "junk"}

    def test_the_other_formats_still_name_the_html(self, monkeypatch):
        seen = {}

        def _fake(name=None, fmt="html", family=None):
            seen.update(name=name, fmt=fmt)
            return "<html>"

        from harness.remote_mcp import server

        monkeypatch.setattr(server.drive_client, "get_audit_report", _fake)
        server.get_audit_report(date="2026-08-27", format="inline")
        assert seen == {"name": "audit_2026-08-27.html", "fmt": "inline"}
