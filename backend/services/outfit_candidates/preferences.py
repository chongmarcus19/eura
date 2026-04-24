"""
Read user style preferences for inspo discovery.

Reads from existing tables (no new data collection):
  - users.color_palette          (selfie analysis from onboarding)
  - user_style_dna.style_preferences  (Pinterest sync + taste ledger)
  - user_style_dna.color_preferences

Returns a normalized dict the SQL filter can consume directly.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)


def get_user_preferences(
    db: ClosetDatabase,
    user_id: str,
    aesthetic_overrides: list[str] | None = None,
    palette_override: dict | None = None,
) -> dict:
    """
    Build the structured preference dict for inspo filtering.

    Args:
        user_id: UUID string
        aesthetic_overrides: optional explicit aesthetics (e.g., from onboarding
            payload during the bridge phase before style_dna sync completes)
        palette_override: optional explicit palette dict

    Returns:
        {
            "aesthetics": ["minimalist", ...],          # for attributes->>'aesthetic' filter
            "preferred_colors": ["navy", "white", ...],  # for attributes->'colors' overlap
            "avoided_colors": ["neon", ...],             # negative filter
            "formality_range": (low, high) | None,       # tuple of ints, or None
        }

    Empty lists for any field mean "no constraint." A user with completely
    blank preferences gets back all-empty lists; the caller should fall back
    to popularity-only ranking with no filters.
    """
    prefs: dict = {
        "aesthetics": [],
        "preferred_colors": [],
        "avoided_colors": [],
        "formality_range": None,
    }

    # Aesthetic picks — from override (onboarding payload), else from style_dna
    if aesthetic_overrides:
        prefs["aesthetics"] = [a.lower().strip() for a in aesthetic_overrides if a]
    else:
        try:
            dna = db.get_user_style_preferences(user_id)
        except Exception as e:
            logger.warning(f"could not load style_dna for {user_id[:8]}: {e}")
            dna = None
        if dna:
            sp = dna.get("style_preferences") or {}
            # Try multiple fields — taste ledger uses different keys depending on source
            picks = sp.get("preferred_vibes") or sp.get("aesthetic_references") or sp.get("aesthetics") or []
            if isinstance(picks, list):
                prefs["aesthetics"] = [str(a).lower().strip() for a in picks if a][:5]

            # Formality range
            fr = sp.get("formality_range") or {}
            low_label = (fr.get("low") or "").lower().strip()
            high_label = (fr.get("high") or "").lower().strip()
            if low_label or high_label:
                prefs["formality_range"] = (
                    _formality_label_to_int(low_label) or 1,
                    _formality_label_to_int(high_label) or 10,
                )

    # Color preferences — palette_override (from selfie analysis), else style_dna
    palette = palette_override
    if palette is None:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT color_palette FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
            if row:
                palette = row.get("color_palette") or {}

    if palette and isinstance(palette, dict):
        bc = palette.get("best_colors") or []
        if isinstance(bc, list):
            prefs["preferred_colors"].extend(str(c).lower().strip() for c in bc[:8] if c)
        ac = palette.get("avoid_colors") or []
        if isinstance(ac, list):
            prefs["avoided_colors"].extend(str(c).lower().strip() for c in ac[:5] if c)

    # Pinterest-derived color prefs from style_dna (in addition to palette)
    try:
        dna = db.get_user_style_preferences(user_id)
    except Exception:
        dna = None
    if dna:
        cp = dna.get("color_preferences") or {}
        gravitates = cp.get("gravitates_toward") or []
        if isinstance(gravitates, list):
            for c in gravitates[:8]:
                c_norm = str(c).lower().strip()
                if c_norm and c_norm not in prefs["preferred_colors"]:
                    prefs["preferred_colors"].append(c_norm)
        avoids = cp.get("avoids") or []
        if isinstance(avoids, list):
            for c in avoids[:5]:
                c_norm = str(c).lower().strip()
                if c_norm and c_norm not in prefs["avoided_colors"]:
                    prefs["avoided_colors"].append(c_norm)

    # Cap to keep SQL filters reasonable
    prefs["preferred_colors"] = prefs["preferred_colors"][:12]
    prefs["avoided_colors"] = prefs["avoided_colors"][:8]

    return prefs


# Mirrors methods/generation/profiles.py mapping
_FORMALITY_LABEL_TO_INT = {
    "very_casual": 1,
    "gym": 2,
    "casual": 3,
    "smart_casual": 5,
    "business_casual": 5,
    "dressy": 6,
    "formal": 7,
    "business_formal": 8,
    "black_tie": 9,
    "gala": 10,
}


def _formality_label_to_int(label: str) -> int | None:
    return _FORMALITY_LABEL_TO_INT.get(label)
