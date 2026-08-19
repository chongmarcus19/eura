"""Photo selection, and the credential loading the first live run died on.

`ensure_backend_env` has a test here because the offline suite structurally could not catch its
absence: every test stubs Drive, and a stub never exercises the code that loads Drive's
credentials. The live run failed with `missing Drive credentials: GOOGLE_OAUTH_*` after 284
offline tests passed. The lesson is not "write more Drive tests" — it is that the *wiring* to a
stubbed dependency needs its own assertion.
"""

from __future__ import annotations

import sys
from pathlib import Path

from harness.review_bank import AUDIT_POOL, Photo, PhotoBank, ensure_backend_env

BACKEND = Path(__file__).resolve().parents[2] / "backend"


def _bank(*names: str) -> PhotoBank:
    return PhotoBank([{"name": n, "id": f"id_{n}", "link": f"http://d/{n}"} for n in names])


MENS = ("mens_casual_a_01.jpg", "mens_smart_b_02.jpg", "mens_casual_c_03.jpg")
WOMENS = ("womens_smart_d_04.jpg", "womens_casual_e_05.jpg")
NEUTRAL = ("random_thing.jpg",)


# --------------------------------------------------------------------------
# the credential wiring
# --------------------------------------------------------------------------


def test_ensure_backend_env_puts_backend_on_the_path():
    ensure_backend_env()
    assert str(BACKEND) in sys.path


def test_ensure_backend_env_does_not_override_an_already_set_variable(monkeypatch):
    """A box that exports real credentials must not have them replaced by a checked-out .env."""
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "set-by-the-environment")
    ensure_backend_env()
    import os

    assert os.environ["GOOGLE_OAUTH_CLIENT_ID"] == "set-by-the-environment"


def test_ensure_backend_env_is_safe_to_call_repeatedly():
    ensure_backend_env()
    before = list(sys.path)
    ensure_backend_env()
    assert sys.path.count(str(BACKEND)) == before.count(str(BACKEND))


def test_from_drive_loads_credentials_before_reaching_for_drive(monkeypatch):
    """The actual regression. Ordering matters: importing drive_images first and loading the env
    afterwards fails exactly the way the live run did."""
    order: list[str] = []

    import harness.review_bank as rb

    monkeypatch.setattr(rb, "ensure_backend_env", lambda: order.append("env"))

    import board_mcp.drive_images as di

    monkeypatch.setattr(di, "list_images", lambda folder=None: order.append("drive") or [])

    PhotoBank.from_drive("Eura Visual QA (pipeline)")
    assert order == ["env", "drive"], f"credentials must load first, got {order}"


# --------------------------------------------------------------------------
# selection
# --------------------------------------------------------------------------


def test_gender_comes_from_the_filename_prefix():
    b = _bank(*MENS, *WOMENS, *NEUTRAL)
    assert b.coverage() == {"men": 3, "women": 2, "unknown": 1}


def test_an_unclassifiable_photo_is_excluded_rather_than_shared():
    """A women's outfit in front of a male persona makes every stage fight its inputs, and reads
    as a pipeline failure that is not one."""
    b = _bank(*MENS, *NEUTRAL)
    assert all(p.gender == "men" for p in b.for_gender("male"))
    assert "random_thing.jpg" not in [p.name for p in b.for_gender("male")]


def test_the_same_persona_draws_the_same_photo_every_time():
    """A run has to be replayable from its log; random choice would need a seed threaded through
    every caller to get there."""
    b = _bank(*MENS)
    assert b.pick("male", "test_audit_jordan").name == b.pick("male", "test_audit_jordan").name


def test_different_personas_draw_different_photos():
    """Otherwise a two-persona run shows both of them the same outfit and calls it coverage."""
    b = _bank(*MENS)
    picks = {b.pick("male", k).name for k in ("test_audit_jordan", "test_audit_miles", "test_audit_cal")}
    assert len(picks) > 1


def test_selection_does_not_depend_on_the_order_drive_returned():
    """Drive's listing order is not a contract; a pick that moved with it would not replay."""
    a = _bank(*MENS).pick("male", "k")
    b = _bank(*reversed(MENS)).pick("male", "k")
    assert a.name == b.name


def test_an_empty_arm_returns_none_rather_than_crossing_genders():
    """A thin women's arm is a fact the report should state (F-009), not something the bank
    papers over by handing back a men's photo."""
    assert _bank(*MENS).pick("female", "test_audit_elena") is None


def test_a_category_narrowing_falls_back_rather_than_returning_nothing():
    b = _bank(*MENS)
    assert b.pick("male", "k", category="mens_formal") is not None


def test_female_and_women_are_both_accepted_spellings():
    # The roster says "female"; filenames say "womens_". Both reach the caller.
    b = _bank(*WOMENS)
    assert b.pick("female", "k") is not None
    assert b.pick("women", "k") is not None


def test_the_photo_carries_what_replay_needs():
    p = _bank(*MENS).pick("male", "k")
    assert p.to_dict().keys() >= {"name", "drive_id", "link", "category", "gender"}


def test_the_default_pool_is_the_audit_pool_not_the_calibration_set():
    """Three folder names invite this mistake and CC has already made it once (F-016)."""
    assert AUDIT_POOL == "Eura Visual QA (pipeline)"


def test_a_photo_with_no_name_is_skipped_rather_than_crashing_the_run():
    b = PhotoBank([{"name": "", "id": "x"}, {"name": "mens_casual_a_01.jpg", "id": "y"}])
    assert [p.name for p in b.photos] == ["mens_casual_a_01.jpg"]
