"""Unit tests for the shared planning board storage.

Offline: EURA_BOARD_DIR is pointed at tmp_path so nothing touches the real board.

Run:  cd backend && pytest tests/test_board.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import board


def test_post_and_read_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("EURA_BOARD_DIR", str(tmp_path))
    a = board.post_message("desktop", "should we do X given the product goal?")
    b = board.post_message("code", "X costs Y — the impl does Z", ref=a["id"])
    assert a["id"] == 1 and b["id"] == 2 and b["ref"] == 1
    assert a["author"] == "desktop" and b["author"] == "code"
    msgs = board.read_messages()
    assert [m["id"] for m in msgs] == [1, 2]


def test_read_messages_since_id(tmp_path, monkeypatch):
    monkeypatch.setenv("EURA_BOARD_DIR", str(tmp_path))
    board.post_message("desktop", "one")
    board.post_message("code", "two")
    board.post_message("desktop", "three")
    new = board.read_messages(since_id=2)  # only what's after id 2
    assert [m["text"] for m in new] == ["three"]


def test_post_rejects_bad_author_and_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("EURA_BOARD_DIR", str(tmp_path))
    assert "error" in board.post_message("robot", "hi")
    assert "error" in board.post_message("code", "   ")


def test_design_log_append_and_read(tmp_path, monkeypatch):
    monkeypatch.setenv("EURA_BOARD_DIR", str(tmp_path))
    assert board.read_doc() == ""  # empty before anything
    board.append_design_note("Vouch model", "eura_take is Eura's; user_take is yours.", author="code")
    board.append_design_note("PR gate", "Brand changes ship via PR for Marcus.", author="desktop")
    doc = board.read_doc()
    assert "## Vouch model" in doc and "_code ·" in doc
    assert "## PR gate" in doc and "_desktop ·" in doc


def test_design_note_requires_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("EURA_BOARD_DIR", str(tmp_path))
    assert "error" in board.append_design_note("", "body")
    assert "error" in board.append_design_note("head", "")
