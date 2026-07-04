"""Unit tests for session_memory._shape_wardrobe.

Turns closet_items wardrobe rows into the {text, source, confidence} shape the coaching prompt
tiers on: NULL source -> assertive `seen` default, NULL confidence -> the source's anchor, then
recency decay applied at read time.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.confidence import BOUGHT, DECAY_FLOOR, HEARD_DEFAULT, SEEN_BASE
from services.memory.session_memory import _shape_wardrobe


def test_empty_and_none_return_empty_list():
    assert _shape_wardrobe([]) == []
    assert _shape_wardrobe(None) == []


def test_null_source_defaults_to_seen():
    out = _shape_wardrobe([{"text": "legacy item", "source": None, "confidence": None, "last_referenced_at": None}])
    assert out[0]["source"] == "seen"
    assert out[0]["confidence"] == SEEN_BASE  # NULL confidence -> seen anchor


def test_null_confidence_falls_back_to_source_anchor():
    rows = [
        {"text": "b", "source": "bought", "confidence": None, "last_referenced_at": None},
        {"text": "h", "source": "heard", "confidence": None, "last_referenced_at": None},
    ]
    out = {r["text"]: r["confidence"] for r in _shape_wardrobe(rows)}
    assert out["b"] == BOUGHT
    assert out["h"] == HEARD_DEFAULT


def test_no_timestamp_leaves_confidence_undecayed():
    out = _shape_wardrobe([{"text": "x", "source": "seen", "confidence": 0.85, "last_referenced_at": None}])
    assert out[0]["confidence"] == 0.85


def test_recent_reference_barely_decays_stale_reference_floors():
    now = datetime.now(timezone.utc)
    rows = [
        {"text": "fresh", "source": "heard", "confidence": 0.6, "last_referenced_at": now - timedelta(days=1)},
        {"text": "stale", "source": "heard", "confidence": 0.6, "last_referenced_at": now - timedelta(days=400)},
    ]
    out = {r["text"]: r["confidence"] for r in _shape_wardrobe(rows)}
    assert 0.58 <= out["fresh"] <= 0.6  # ~0.01/day loss
    assert out["stale"] == DECAY_FLOOR  # floored, still available for matching


def test_preserves_text_and_real_source():
    out = _shape_wardrobe([{"text": "navy blazer", "source": "bought", "confidence": 0.95, "last_referenced_at": None}])
    assert out[0]["text"] == "navy blazer"
    assert out[0]["source"] == "bought"
