"""Safe output trim (board #468): B drops mechanics.evidence; C drops fix.consequence and
direction_alignment.note. All three were unread downstream (C's digest + narrator + disposition
ignore mechanics; consequence/note are unvoiced), so dropping them cuts output tokens on the two
long-pole Sonnet calls with no verdict movement. B's assessment stays FULL-LENGTH (#346/#348 holds).

These pin that the trimmed emit shapes parse AND the retired fields default cleanly — so both the new
terse output and any persisted pre-#468 artifact round-trip.
"""

from __future__ import annotations

from services.reasoner.pipeline import _map_mechanic
from services.reasoner.schema import DirectionAlignment, Fix, MechanicNote


def test_mechanic_parses_without_evidence():
    m = _map_mechanic({"assessment": "the jacket length balances the trousers", "status": "working"})
    assert m.assessment == "the jacket length balances the trousers"  # assessment kept, full-length
    assert m.status == "working"
    assert m.evidence == ""  # retired field defaults — no KeyError on the terse shape


def test_mechanic_still_reads_legacy_evidence():
    m = _map_mechanic({"assessment": "a", "status": "minor", "evidence": "legacy prose"})
    assert m.evidence == "legacy prose"  # pre-#468 persisted artifacts still round-trip


def test_schema_defaults_for_retired_fields():
    # constructing without the dropped fields must not raise (they carry defaults now)
    assert MechanicNote(assessment="a", status="working").evidence == ""
    assert DirectionAlignment(aligned="on_lane").note == ""
    # consequence is the retired C field and defaults to None; taste_direction is KEPT (required)
    f = Fix(rank=1, addresses_break_id="b1", fix="swap the belt", taste_direction="rugged workwear", source="gap")
    assert f.consequence is None
