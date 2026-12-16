"""
Profile Computer — Aggregates style signals into a taste profile.

Merges signal data (from Pinterest onboarding + uploads) with closet data
using dynamic weighting:
    signal_weight = min(0.4, signal_count / (signal_count + closet_count))
    closet_weight = 1.0 - signal_weight

This ensures Pinterest never dominates the closet, but still has meaningful
influence when the user has provided reference images.

Output shape (consumed by routes/style_signals.py → GET /style/profile):
{
    "summary": str,           # AI-generated one-liner
    "colors": [{"name": str, "count": int}, ...],   # Top 8
    "vibes":  [{"name": str, "percentage": int}, ...],  # Top 5
    "formality": {"min": int, "max": int, "avg": float},
    "stats": {"closet_items": int, "signal_count": int},
}
"""

import json
import logging

logger = logging.getLogger(__name__)


def compute_taste_profile(user_id: str, db) -> dict:
    """
    Compute a unified taste profile from style signals + closet items.

    Args:
        user_id: User UUID
        db: ClosetDatabase instance (used for raw queries)

    Returns:
        Taste profile dict (see module docstring for shape)
    """
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()

            # ── Fetch style signals ──────────────────────────────────
            cursor.execute(
                """
                SELECT attributes FROM style_signals
                WHERE user_id = %s
                ORDER BY created_at DESC
            """,
                (user_id,),
            )
            signal_rows = cursor.fetchall()

            # ── Fetch closet item count + closet style data ──────────
            cursor.execute(
                """
                SELECT color, formality, style, semantic_data
                FROM closet_items
                WHERE user_id = %s
            """,
                (user_id,),
            )
            closet_rows = cursor.fetchall()

        signal_count = len(signal_rows)
        closet_count = len(closet_rows)

        # ── Aggregate signals ────────────────────────────────────
        signal_colors: dict[str, int] = {}
        signal_vibes: dict[str, int] = {}
        signal_formality: list[int] = []

        for row in signal_rows:
            attrs = row["attributes"]
            if isinstance(attrs, str):
                attrs = json.loads(attrs)

            for color in attrs.get("colors", []):
                c = color.lower().strip()
                signal_colors[c] = signal_colors.get(c, 0) + 1
            for vibe in attrs.get("vibes", []):
                v = vibe.lower().strip()
                signal_vibes[v] = signal_vibes.get(v, 0) + 1
            if "formality" in attrs:
                signal_formality.append(int(attrs["formality"]))

        # ── Aggregate closet data ────────────────────────────────
        closet_colors: dict[str, int] = {}
        closet_vibes: dict[str, int] = {}
        closet_formality: list[int] = []

        for row in closet_rows:
            if row["color"]:
                c = row["color"].lower().replace("_", " ")
                closet_colors[c] = closet_colors.get(c, 0) + 1

            formality = row["formality"]
            if formality is None and row.get("semantic_data"):
                sd = row["semantic_data"]
                if isinstance(sd, str):
                    sd = json.loads(sd)
                formality = sd.get("formality") or sd.get("formality_level")
            if formality is not None:
                closet_formality.append(int(formality))

            if row["style"]:
                s = row["style"].lower().replace("_", " ")
                closet_vibes[s] = closet_vibes.get(s, 0) + 1

            sd = row.get("semantic_data")
            if sd:
                if isinstance(sd, str):
                    sd = json.loads(sd)
                for vibe in sd.get("vibes") or []:
                    if isinstance(vibe, str):
                        v = vibe.lower()
                        closet_vibes[v] = closet_vibes.get(v, 0) + 1

        # ── Dynamic weighting ────────────────────────────────────
        # signal_weight capped at 0.4 so Pinterest never dominates closet
        if signal_count + closet_count > 0:
            signal_weight = min(0.4, signal_count / (signal_count + closet_count))
        else:
            signal_weight = 0.0
        closet_weight = 1.0 - signal_weight

        # ── Merge colors ─────────────────────────────────────────
        merged_colors: dict[str, float] = {}
        if signal_count > 0 and closet_count > 0:
            for c, cnt in closet_colors.items():
                merged_colors[c] = cnt * closet_weight
            for c, cnt in signal_colors.items():
                merged_colors[c] = merged_colors.get(c, 0) + cnt * signal_weight
        elif signal_count > 0:
            merged_colors = {c: float(cnt) for c, cnt in signal_colors.items()}
        else:
            merged_colors = {c: float(cnt) for c, cnt in closet_colors.items()}

        top_colors = sorted(merged_colors.items(), key=lambda x: x[1], reverse=True)[:8]

        # ── Merge vibes ──────────────────────────────────────────
        merged_vibes: dict[str, float] = {}
        if signal_count > 0 and closet_count > 0:
            for v, cnt in closet_vibes.items():
                merged_vibes[v] = cnt * closet_weight
            for v, cnt in signal_vibes.items():
                merged_vibes[v] = merged_vibes.get(v, 0) + cnt * signal_weight
        elif signal_count > 0:
            merged_vibes = {v: float(cnt) for v, cnt in signal_vibes.items()}
        else:
            merged_vibes = {v: float(cnt) for v, cnt in closet_vibes.items()}

        top_vibes = sorted(merged_vibes.items(), key=lambda x: x[1], reverse=True)[:5]

        # ── Merge formality ──────────────────────────────────────
        all_formality = closet_formality + signal_formality
        formality_range = {
            "min": min(all_formality) if all_formality else 5,
            "max": max(all_formality) if all_formality else 5,
            "avg": round(sum(all_formality) / len(all_formality), 1) if all_formality else 5.0,
        }

        # ── Vibe percentages ────────────────────────────────────
        total_vibe_weight = sum(w for _, w in top_vibes) if top_vibes else 1
        vibes_with_pct = [{"name": name, "percentage": int(w / total_vibe_weight * 100)} for name, w in top_vibes]

        # ── Summary ──────────────────────────────────────────────
        summary = _generate_summary(
            top_colors,
            top_vibes,
            formality_range,
            closet_count,
            signal_count,
        )

        profile = {
            "summary": summary,
            "colors": [{"name": c, "count": int(round(w))} for c, w in top_colors],
            "vibes": vibes_with_pct,
            "formality": formality_range,
            "stats": {
                "closet_items": closet_count,
                "signal_count": signal_count,
            },
        }

        logger.info(
            f"[TASTE_PROFILE] Computed for user {user_id[:8]}: "
            f"{signal_count} signals, {closet_count} closet items, "
            f"signal_weight={signal_weight:.2f}"
        )
        return profile

    except Exception as e:
        logger.error(f"[TASTE_PROFILE] Failed for user {user_id[:8]}: {e}")
        return {
            "summary": "We couldn't compute your taste profile yet. Add reference images or closet items to get started.",
            "colors": [],
            "vibes": [],
            "formality": {"min": 5, "max": 5, "avg": 5.0},
            "stats": {"closet_items": 0, "signal_count": 0},
        }


def _generate_summary(
    top_colors: list,
    top_vibes: list,
    formality: dict,
    closet_count: int,
    signal_count: int,
) -> str:
    """Generate a human-readable style summary."""
    if signal_count == 0 and closet_count == 0:
        return "Add reference images to help Eura understand your style aspirations."

    if signal_count == 0:
        return _closet_only_summary(top_colors, top_vibes, formality, closet_count)

    top_color = top_colors[0][0] if top_colors else "neutral"
    top_vibe = top_vibes[0][0] if top_vibes else "casual"

    avg = formality["avg"]
    if avg >= 7:
        formality_desc = "formal"
    elif avg >= 5:
        formality_desc = "smart-casual"
    else:
        formality_desc = "casual"

    parts = [
        f"Your style references lean toward {top_vibe} aesthetics with {top_color} tones.",
        f"Your formality range is {formality_desc} ({formality['min']}-{formality['max']} on a 10-point scale).",
    ]

    if signal_count > 5:
        parts.append(f"Based on {signal_count} references, you're drawn to cohesive, intentional looks.")

    if closet_count > 0:
        parts.append(f"Your {closet_count}-item closet aligns with these preferences.")

    return " ".join(parts)


def _closet_only_summary(top_colors, top_vibes, formality, closet_count):
    """Summary when only closet data exists."""
    if not top_colors and not top_vibes:
        return "Your closet is ready for analysis. Add reference images to refine your style profile."

    top_color = top_colors[0][0] if top_colors else "neutral"
    top_vibe = top_vibes[0][0] if top_vibes else "casual"

    avg = formality["avg"]
    if avg >= 7:
        formality_desc = "formal"
    elif avg >= 5:
        formality_desc = "smart-casual"
    else:
        formality_desc = "casual"

    return (
        f"Based on your {closet_count} closet items: "
        f"Your closet leans {top_vibe} with a preference for {top_color} tones. "
        f"Most items fall in the {formality_desc} range ({formality['min']}-{formality['max']}). "
        "Upload reference images to show Eura your style aspirations."
    )
