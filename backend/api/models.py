"""
Database models for Mira API.
Extends the existing database schema with additional tables for authentication and extended user data.
"""

import hashlib
import json
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase


class UserModel:
    """
    Extended user model for API with authentication support.
    Wraps the existing ClosetDatabase to add authentication fields.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def create_user(
        self,
        email: str,
        password_hash: str,
        name: str,
        style_profile: dict | None = None,
        preferences: dict | None = None,
    ) -> dict | None:
        """
        Create a new user with authentication support.

        Args:
            email: User email address
            password_hash: Hashed password
            name: Display name
            style_profile: Optional style preferences
            preferences: Optional app preferences

        Returns:
            User dict with id, or None if email exists
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # Check if email already exists
            cursor.execute("SELECT user_id FROM users WHERE email = %s", (email,))
            if cursor.fetchone():
                return None

            user_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)

            # Prepare default preferences
            default_preferences = {
                "notifications": True,
                "darkMode": False,
                "language": "en",
                "measurementUnit": "metric",
            }
            if preferences:
                default_preferences.update(preferences)

            cursor.execute(
                """
                INSERT INTO users (
                    user_id, email, password_hash, name,
                    preferences,
                    created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING user_id, email, name, preferences, created_at, updated_at
            """,
                (
                    user_id,
                    email,
                    password_hash,
                    name,
                    json.dumps(default_preferences),
                    now,
                    now,
                ),
            )

            row = cursor.fetchone()
            conn.commit()  # Commit user creation first

        # Create user_style_dna entry if style_profile provided (after user exists)
        if row and style_profile:
            style_dna_model = StyleDNAModel(db=self.db)
            style_dna_model.update_style_dna(user_id=user_id, style_preferences=style_profile, source="manual")

        if row:
            return self._row_to_user_dict(row)
        return None

    def get_user_by_email(self, email: str) -> dict | None:
        """Get user by email address."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, email, password_hash, name,
                       preferences, created_at, updated_at
                FROM users WHERE email = %s
            """,
                (email,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_user_dict(row, include_password=True)
            return None

    def get_user_by_id(self, user_id: str) -> dict | None:
        """Get user by ID."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, email, name,
                       preferences, created_at, updated_at
                FROM users WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_user_dict(row)
            return None

    def get_user_by_google_id(self, google_id: str) -> dict | None:
        """Get user by Google sub ID."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, email, password_hash, name,
                       preferences, created_at, updated_at
                FROM users WHERE google_id = %s
            """,
                (google_id,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_user_dict(row, include_password=True)
            return None

    def get_user_by_apple_id(self, apple_id: str) -> dict | None:
        """Get user by Apple sub ID."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, email, password_hash, name,
                       preferences, created_at, updated_at
                FROM users WHERE apple_id = %s
            """,
                (apple_id,),
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_user_dict(row, include_password=True)
            return None

    def create_social_user(
        self,
        email: str | None,
        name: str | None,
        google_id: str | None = None,
        apple_id: str | None = None,
    ) -> dict | None:
        """Create a new user from a social login (no password)."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # If email provided, check for existing account
            if email:
                cursor.execute("SELECT user_id FROM users WHERE email = %s", (email,))
                if cursor.fetchone():
                    return None  # caller should link instead

            user_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            default_preferences = {
                "notifications": True,
                "darkMode": False,
                "language": "en",
                "measurementUnit": "metric",
            }

            cursor.execute(
                """
                INSERT INTO users (
                    user_id, email, name, preferences,
                    google_id, apple_id,
                    created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING user_id, email, name, preferences, created_at, updated_at
            """,
                (
                    user_id,
                    email,
                    name or "User",
                    json.dumps(default_preferences),
                    google_id,
                    apple_id,
                    now,
                    now,
                ),
            )

            row = cursor.fetchone()
            conn.commit()

        if row:
            return self._row_to_user_dict(row)
        return None

    def link_google_id(self, user_id: str, google_id: str) -> None:
        """Link a Google account to an existing user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET google_id = %s, updated_at = %s WHERE user_id = %s",
                (google_id, datetime.now(timezone.utc), user_id),
            )

    def link_apple_id(self, user_id: str, apple_id: str) -> None:
        """Link an Apple account to an existing user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET apple_id = %s, updated_at = %s WHERE user_id = %s",
                (apple_id, datetime.now(timezone.utc), user_id),
            )

    def update_user(
        self,
        user_id: str,
        name: str | None = None,
        style_profile: dict | None = None,
        preferences: dict | None = None,
        password_hash: str | None = None,
    ) -> dict | None:
        """Update user fields."""
        updates = []
        params = []

        if name is not None:
            updates.append("name = %s")
            params.append(name)
        if style_profile is not None:
            # Update style DNA in user_style_dna table instead
            style_dna_model = StyleDNAModel(db=self.db)
            style_dna_model.update_style_dna(user_id=user_id, style_preferences=style_profile, source="manual")
        if preferences is not None:
            updates.append("preferences = %s")
            params.append(json.dumps(preferences))
        if password_hash is not None:
            updates.append("password_hash = %s")
            params.append(password_hash)

        if not updates:
            return self.get_user_by_id(user_id)

        updates.append("updated_at = %s")
        params.append(datetime.now(timezone.utc))
        params.append(user_id)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                UPDATE users SET {", ".join(updates)}
                WHERE user_id = %s
                RETURNING user_id, email, name,
                          preferences, created_at, updated_at
            """,
                params,
            )
            row = cursor.fetchone()
            if row:
                return self._row_to_user_dict(row)
            return None

    def get_weather_location(self, user_id: str) -> str | None:
        """What to send Tomorrow.io: coordinates from the picker, or a city typed
        before it existed. None if unset.

        Read on every ambient-context resolve, so it stays a single indexed-PK
        lookup rather than anything cleverer.
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT weather_location FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
            return row["weather_location"] if row else None

    def get_weather_location_display(self, user_id: str) -> dict | None:
        """Both halves, for the settings row: the stored query and its label.

        Falls back to showing the raw query when there is no label — rows written
        before the picker hold a typed city name, which is perfectly displayable.
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT weather_location, weather_location_label FROM users WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "location": row["weather_location"],
                "label": row["weather_location_label"] or row["weather_location"],
            }

    def set_weather_location(self, user_id: str, location: str | None, label: str | None = None) -> bool:
        """Store (or clear) the user's weather location. Returns False if no such user.

        None clears BOTH columns — that is how "remove" works, and it puts Eura
        back to season-only coaching rather than leaving stale weather behind. A
        label without a location would be a row that displays a place we cannot
        resolve, so the two always move together.
        """
        cleaned = location.strip() if isinstance(location, str) else None
        cleaned_label = label.strip() if isinstance(label, str) else None
        if not cleaned:
            cleaned, cleaned_label = None, None

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET weather_location = %s, weather_location_label = %s, "
                "updated_at = CURRENT_TIMESTAMP WHERE user_id = %s",
                (cleaned, cleaned_label, user_id),
            )
            return cursor.rowcount > 0

    def set_apple_refresh_token(self, user_id: str, refresh_token: str) -> None:
        """Store the Apple refresh token so deletion can revoke it (audit F5)."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET apple_refresh_token = %s WHERE user_id = %s",
                (refresh_token, user_id),
            )

    def get_apple_refresh_token(self, user_id: str) -> str | None:
        """Read the stored Apple refresh token. None when the user never signed
        in with Apple, or signed in before F5 shipped."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT apple_refresh_token FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
            return row["apple_refresh_token"] if row else None

    def delete_user(self, user_id: str) -> bool:
        """Delete user and all associated data."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            return cursor.rowcount > 0

    def get_user_stats(self, user_id: str) -> dict:
        """Get user statistics."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # Count items
            cursor.execute("SELECT COUNT(*) FROM closet_items WHERE user_id = %s", (user_id,))
            total_items = cursor.fetchone()["count"]

            # Count outfits
            cursor.execute("SELECT COUNT(*) FROM outfits WHERE user_id = %s", (user_id,))
            total_outfits = cursor.fetchone()["count"]

            # Count favorites (items marked as favorite in semantic_data)
            cursor.execute(
                """
                SELECT COUNT(*) FROM closet_items 
                WHERE user_id = %s 
                AND (semantic_data->>'is_favorite')::boolean = true
            """,
                (user_id,),
            )
            result = cursor.fetchone()
            favorite_items = result["count"] if result else 0

            return {"totalItems": total_items, "totalOutfits": total_outfits, "favoriteItems": favorite_items}

    def _row_to_user_dict(self, row: dict, include_password: bool = False) -> dict:
        """Convert database row to user dictionary.
        Note: Does not fetch style DNA to avoid connection issues.
        Use get_user_with_style_dna() if you need style preferences."""
        user_id = str(row["user_id"])

        user = {
            "id": user_id,
            "email": row["email"],
            "name": row["name"],
            "styleProfile": {},  # Fetch separately via StyleDNAModel if needed
            "preferences": row.get("preferences")
            or {"notifications": True, "darkMode": False, "language": "en", "measurementUnit": "metric"},
            "createdAt": row["created_at"].isoformat() if row.get("created_at") else None,
            "updatedAt": row["updated_at"].isoformat() if row.get("updated_at") else None,
        }

        if include_password and "password_hash" in row:
            user["password_hash"] = row["password_hash"]

        return user

    def get_user_with_style_dna(self, user_id: str) -> dict | None:
        """Get user by ID with style DNA included."""
        user = self.get_user_by_id(user_id)
        if not user:
            return None

        # Fetch style DNA
        style_dna_model = StyleDNAModel(db=self.db)
        style_dna = style_dna_model.get_style_dna(user_id)
        if style_dna:
            user["styleProfile"] = style_dna.get("stylePreferences", {})
            user["styleDNA"] = style_dna

        return user

    # ============================================
    # Styling Profile Methods (V1.5)
    # ============================================

    def get_style_dials(self, user_id: str) -> dict | None:
        """
        Get user's style dials.

        Returns:
            Dict with dial values and metadata, or None if user not found
            {
                "style_dials": {"structured_relaxed": 5.0, ...},
                "dials_source": "pinterest" | "default" | "manual",
                "dials_initialized_at": "2026-02-04T12:00:00",
                "outfit_feedback_count": 10
            }
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT style_dials, dials_source, dials_initialized_at, outfit_feedback_count
                FROM users WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            if not row:
                return None

            return {
                "style_dials": row["style_dials"]
                or {
                    "structured_relaxed": 5.0,
                    "minimal_maximal": 5.0,
                    "quiet_loud": 5.0,
                    "classic_experimental": 5.0,
                    "contrast": 5.0,
                },
                "dials_source": row["dials_source"],
                "dials_initialized_at": row["dials_initialized_at"].isoformat()
                if row["dials_initialized_at"]
                else None,
                "outfit_feedback_count": row["outfit_feedback_count"] or 0,
            }

    def update_style_dials(self, user_id: str, dials: dict[str, float], source: str = "manual") -> bool:
        """
        Update user's style dials.

        Args:
            user_id: User ID
            dials: Dict with dial values (0-10 scale)
                   {"structured_relaxed": 7.5, "minimal_maximal": 4.0, ...}
            source: Source of dials ('pinterest', 'manual', 'feedback', 'closet')

        Returns:
            True if updated successfully

        Raises:
            ValueError: If dials are invalid
        """
        # Validate all 5 required dials are present
        required_dials = ["structured_relaxed", "minimal_maximal", "quiet_loud", "classic_experimental", "contrast"]
        missing_dials = [d for d in required_dials if d not in dials]
        if missing_dials:
            raise ValueError(f"Missing required dials: {missing_dials}")

        # Validate all values are in 0-10 range
        invalid_values = {k: v for k, v in dials.items() if not (0 <= v <= 10)}
        if invalid_values:
            raise ValueError(f"Dial values must be between 0 and 10. Invalid: {invalid_values}")

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            # Set dials_initialized_at only if NULL (first time), always update dials_last_updated
            cursor.execute(
                """
                UPDATE users
                SET style_dials = %s,
                    dials_source = %s,
                    dials_initialized_at = COALESCE(dials_initialized_at, NOW()),
                    dials_last_updated = NOW(),
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (json.dumps(dials), source, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_color_palette(self, user_id: str) -> dict | None:
        """
        Get user's color palette (from selfie analysis).

        Returns:
            Color palette dict or None
            {
                "season": "Soft Autumn",
                "best_colors": ["warm beige", "olive", "rust"],
                "avoid_colors": ["bright white", "cool gray"],
                "undertone": "warm",
                "analyzed_at": "2026-02-04T12:00:00"
            }
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT color_palette
                FROM users WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            if not row or not row["color_palette"]:
                return None

            return row["color_palette"]

    def update_color_palette(self, user_id: str, palette: dict, source: str = "manual") -> bool:
        """
        Update user's color palette from selfie analysis.

        Args:
            user_id: User ID
            palette: Color palette dict from analyzer
            source: Source of analysis ('webcam_analysis', 'manual', 'ai_detection')

        Returns:
            True if updated successfully
        """
        # Add source and timestamp to palette
        palette_with_metadata = {
            **palette,
            "source": source,
            "updated_at": palette.get("analyzed_at") or palette.get("updated_at"),
        }

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET color_palette = %s,
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (json.dumps(palette_with_metadata), user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_colors_i_like(self, user_id: str) -> list[str] | None:
        """
        Get user's manually selected favorite colors.

        Args:
            user_id: User ID

        Returns:
            List of color names or None if not set
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT colors_i_like
                FROM users WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            if not row or not row["colors_i_like"]:
                return None

            # Handle both array format ['color1', 'color2'] and object format {"colors": [...]}
            colors_data = row["colors_i_like"]
            if isinstance(colors_data, list):
                return colors_data if colors_data else None
            elif isinstance(colors_data, dict):
                return colors_data.get("colors", None)
            else:
                return None

    def update_colors_i_like(self, user_id: str, colors: list[str]) -> bool:
        """
        Update user's manually selected favorite colors.

        Args:
            user_id: User ID
            colors: List of color names ["black", "navy", "olive"]

        Returns:
            True if updated successfully
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET colors_i_like = %s,
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (json.dumps({"colors": colors}), user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    # ============================================
    # Onboarding Methods
    # ============================================

    def get_onboarding_status(self, user_id: str) -> dict:
        """
        Get per-step onboarding completion status.

        Returns:
            Dict with overall status and per-step completion
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT onboarding_completed_at, color_palette_completed_at, pinterest_connected_at
                FROM users WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            if not row:
                return {
                    "onboarding_completed": False,
                    "onboarding_completed_at": None,
                    "steps": {
                        "color_palette": {"completed": False, "completed_at": None},
                        "pinterest": {"completed": False, "completed_at": None},
                        "fit_preference": {"completed": False},
                    },
                }

            # Check fit_preference from style_preferences in user_style_dna
            fit_completed = False
            try:
                from api.models import StyleDNAModel

                style_dna_model = StyleDNAModel(db=self.db)
                style_dna = style_dna_model.get_style_dna(user_id)
                if style_dna and style_dna.get("stylePreferences", {}).get("fit_preference"):
                    fit_completed = True
            except Exception:
                pass

            return {
                "onboarding_completed": row["onboarding_completed_at"] is not None,
                "onboarding_completed_at": row["onboarding_completed_at"].isoformat()
                if row["onboarding_completed_at"]
                else None,
                "steps": {
                    "color_palette": {
                        "completed": row["color_palette_completed_at"] is not None,
                        "completed_at": row["color_palette_completed_at"].isoformat()
                        if row["color_palette_completed_at"]
                        else None,
                    },
                    "pinterest": {
                        "completed": row["pinterest_connected_at"] is not None,
                        "completed_at": row["pinterest_connected_at"].isoformat()
                        if row["pinterest_connected_at"]
                        else None,
                    },
                    "fit_preference": {"completed": fit_completed},
                },
            }

    def complete_onboarding(self, user_id: str) -> bool:
        """Mark onboarding as complete. Idempotent — only sets if not already set."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET onboarding_completed_at = COALESCE(onboarding_completed_at, NOW()),
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (user_id,),
            )
            return cursor.rowcount > 0

    def set_onboarding_gender(self, user_id: str, gender: str) -> bool:
        """Persist the onboarding gender pick to BOTH backend gender reads (convergence
        Cluster A — the onboarding write was the gap; every user's gender_preference was NULL).

        Two separate reads, two targets, one atomic write:
          - ``users.gender_preference`` — the coaching-context / persona read (mira_controller,
            eura_persona, the coaching prompt). Stored VERBATIM as the onboarding id
            ("womenswear"/"menswear"/"both-fluid"): eura_persona already branches on the raw
            "womenswear" form, so this is the shape those readers expect.
          - ``users.known_facts.clothing_gender`` — the mart/shop gender lane (chat_handlers
            reads it through ``normalize_gender``). Stored NORMALIZED ("men"/"women"). Merged
            into the flat known_facts JSON without clobbering other identity facts.

        "both-fluid" normalizes to "" → clothing_gender is deliberately LEFT UNSET so the shop
        lane keeps its men-first launch default; a later conversation cue can still set it.
        Idempotent; returns False if no users row matched (so a lost write is visible, not silent)."""
        from services.mart.garment_vocab import normalize_gender

        gp = (gender or "").strip()
        if not gp:
            return False
        clothing_gender = normalize_gender(gp)  # "men"/"women"; "" for both-fluid/unknown
        now = datetime.now(timezone.utc)
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if clothing_gender:
                cursor.execute(
                    """
                    UPDATE users
                    SET gender_preference = %s,
                        known_facts = COALESCE(known_facts, '{}'::jsonb)
                                      || jsonb_build_object('clothing_gender', %s::text),
                        mart_profile_version = mart_profile_version + 1,
                        updated_at = %s
                    WHERE user_id = %s
                    """,
                    (gp, clothing_gender, now, user_id),
                )
            else:
                cursor.execute(
                    """UPDATE users
                       SET gender_preference = %s,
                           mart_profile_version = mart_profile_version + 1,
                           updated_at = %s
                       WHERE user_id = %s""",
                    (gp, now, user_id),
                )
            return cursor.rowcount > 0

    def set_color_palette_completed(self, user_id: str) -> bool:
        """Mark color palette step as completed. Idempotent."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET color_palette_completed_at = COALESCE(color_palette_completed_at, NOW()),
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (user_id,),
            )
            return cursor.rowcount > 0

    def set_pinterest_connected(self, user_id: str) -> bool:
        """Mark Pinterest connection step as completed. Idempotent."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET pinterest_connected_at = COALESCE(pinterest_connected_at, NOW()),
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (user_id,),
            )
            return cursor.rowcount > 0

    def track_outfit_feedback(self, user_id: str, outfit_id: str, action: str, context: str | None = None) -> int:
        """
        Track user's feedback on an outfit (save/reject/like/dislike).

        Args:
            user_id: User ID
            outfit_id: Outfit ID
            action: 'save' | 'reject' | 'like' | 'dislike'
            context: Optional context string ('office', 'date', 'casual')

        Returns:
            Feedback ID

        Raises:
            ValueError: If action is not valid
        """
        # Validate action
        valid_actions = ["save", "reject", "like", "dislike"]
        if action not in valid_actions:
            raise ValueError(f"Invalid action '{action}'. Must be one of: {valid_actions}")
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # Get current dials for snapshot (inline query to avoid nested connection)
            cursor.execute(
                """
                SELECT style_dials
                FROM users
                WHERE user_id = %s
            """,
                (user_id,),
            )
            dial_row = cursor.fetchone()
            current_dials = dial_row["style_dials"] if dial_row else {}

            # Insert feedback
            cursor.execute(
                """
                INSERT INTO outfit_feedback (
                    user_id, outfit_id, action, context, user_dials_snapshot
                )
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
            """,
                (user_id, outfit_id, action, context, json.dumps(current_dials)),
            )

            feedback_id = cursor.fetchone()["id"]

            # Increment feedback count
            cursor.execute(
                """
                UPDATE users
                SET outfit_feedback_count = outfit_feedback_count + 1
                WHERE user_id = %s
            """,
                (user_id,),
            )

            conn.commit()

        return feedback_id

    def get_outfit_feedback(self, user_id: str, limit: int = 50, action: str | None = None) -> list[dict]:
        """
        Get user's outfit feedback history.

        Args:
            user_id: User ID
            limit: Max number of feedback items to return
            action: Filter by action ('save', 'reject', 'like', 'dislike')

        Returns:
            List of feedback dicts
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            if action:
                cursor.execute(
                    """
                    SELECT id, outfit_id, action, context, user_dials_snapshot, created_at
                    FROM outfit_feedback
                    WHERE user_id = %s AND action = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                """,
                    (user_id, action, limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, outfit_id, action, context, user_dials_snapshot, created_at
                    FROM outfit_feedback
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                """,
                    (user_id, limit),
                )

            return [
                {
                    "id": row["id"],
                    "outfit_id": str(row["outfit_id"]),
                    "action": row["action"],
                    "context": row["context"],
                    "user_dials_snapshot": row["user_dials_snapshot"] or {},
                    "created_at": row["created_at"].isoformat(),
                }
                for row in cursor.fetchall()
            ]


class TokenModel:
    """
    Token management for refresh tokens.
    Stores refresh tokens in database for validation and revocation.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def store_refresh_token(self, user_id: str, token_hash: str, expires_at: datetime) -> bool:
        """Store a refresh token."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """
                    INSERT INTO refresh_tokens (user_id, token_hash, expires_at, created_at)
                    VALUES (%s, %s, %s, %s)
                """,
                    (user_id, token_hash, expires_at, datetime.now(timezone.utc)),
                )
                return True
            except Exception:
                return False

    def validate_refresh_token(self, token_hash: str) -> str | None:
        """
        Validate a refresh token and return user_id if valid.
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, expires_at, revoked 
                FROM refresh_tokens 
                WHERE token_hash = %s
            """,
                (token_hash,),
            )
            row = cursor.fetchone()

            if not row:
                return None
            if row["revoked"]:
                return None
            if row["expires_at"] < datetime.now(timezone.utc):
                return None

            return str(row["user_id"])

    def revoke_token(self, token_hash: str) -> bool:
        """Revoke a refresh token."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE refresh_tokens SET revoked = true 
                WHERE token_hash = %s
            """,
                (token_hash,),
            )
            return cursor.rowcount > 0

    def revoke_all_user_tokens(self, user_id: str) -> int:
        """Revoke all tokens for a user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE refresh_tokens SET revoked = true 
                WHERE user_id = %s AND revoked = false
            """,
                (user_id,),
            )
            return cursor.rowcount

    def cleanup_expired_tokens(self) -> int:
        """Remove expired tokens from database."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                DELETE FROM refresh_tokens 
                WHERE expires_at < %s OR revoked = true
            """,
                (datetime.now(timezone.utc),),
            )
            return cursor.rowcount


class PasswordResetModel:
    """
    Password reset token management.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def create_reset_token(self, user_id: str) -> str:
        """Create a password reset token."""
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            # Invalidate any existing tokens for this user
            cursor.execute(
                """
                UPDATE password_reset_tokens SET used = true 
                WHERE user_id = %s AND used = false
            """,
                (user_id,),
            )

            cursor.execute(
                """
                INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, created_at)
                VALUES (%s, %s, %s, %s)
            """,
                (user_id, token_hash, expires_at, datetime.now(timezone.utc)),
            )

        return token

    def validate_and_use_token(self, token: str) -> str | None:
        """
        Validate a reset token and mark it as used.
        Returns user_id if valid.
        """
        token_hash = hashlib.sha256(token.encode()).hexdigest()

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, expires_at, used 
                FROM password_reset_tokens 
                WHERE token_hash = %s
            """,
                (token_hash,),
            )
            row = cursor.fetchone()

            if not row:
                return None
            if row["used"]:
                return None
            if row["expires_at"] < datetime.now(timezone.utc):
                return None

            # Mark as used
            cursor.execute(
                """
                UPDATE password_reset_tokens SET used = true 
                WHERE token_hash = %s
            """,
                (token_hash,),
            )

            return str(row["user_id"])


class ConversationModel:
    """
    Conversation storage for AI chat sessions.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def create_conversation(self, user_id: str, context: dict | None = None) -> dict:
        """Create a new conversation."""
        conversation_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO conversations (conversation_id, user_id, context, started_at)
                VALUES (%s, %s, %s, %s)
                RETURNING conversation_id, user_id, context, started_at, ended_at
            """,
                (conversation_id, user_id, json.dumps(context or {}), now),
            )
            row = cursor.fetchone()
            return self._row_to_conversation_dict(row)

    def get_conversation(self, conversation_id: str) -> dict | None:
        """Get a conversation by ID."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT conversation_id, user_id, context, started_at, ended_at
                FROM conversations WHERE conversation_id = %s
            """,
                (conversation_id,),
            )
            row = cursor.fetchone()
            if row:
                conv = self._row_to_conversation_dict(row)
                conv["messages"] = self.get_messages(conversation_id)
                return conv
            return None

    def get_user_conversations(self, user_id: str, page: int = 1, limit: int = 20) -> list[dict]:
        """Get user's conversation history."""
        offset = (page - 1) * limit

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT c.conversation_id, c.user_id, c.context, c.started_at, c.ended_at,
                       COUNT(m.message_id) as message_count,
                       (SELECT content FROM conversation_messages 
                        WHERE conversation_id = c.conversation_id 
                        ORDER BY timestamp DESC LIMIT 1) as last_message_content,
                       (SELECT timestamp FROM conversation_messages 
                        WHERE conversation_id = c.conversation_id 
                        ORDER BY timestamp DESC LIMIT 1) as last_message_timestamp
                FROM conversations c
                LEFT JOIN conversation_messages m ON c.conversation_id = m.conversation_id
                WHERE c.user_id = %s
                GROUP BY c.conversation_id
                ORDER BY c.started_at DESC
                LIMIT %s OFFSET %s
            """,
                (user_id, limit, offset),
            )

            conversations = []
            for row in cursor.fetchall():
                conv = {
                    "id": str(row["conversation_id"]),
                    "startedAt": row["started_at"].isoformat() if row["started_at"] else None,
                    "endedAt": row["ended_at"].isoformat() if row["ended_at"] else None,
                    "messageCount": row["message_count"] or 0,
                    "lastMessage": {
                        "content": row["last_message_content"] or "",
                        "timestamp": row["last_message_timestamp"].isoformat()
                        if row["last_message_timestamp"]
                        else None,
                    },
                    "context": row["context"],
                }
                conversations.append(conv)
            return conversations

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        attachments: list[dict] | None = None,
        suggestions: list[dict] | None = None,
        actions: list[dict] | None = None,
    ) -> dict:
        """Add a message to a conversation."""
        message_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO conversation_messages 
                (message_id, conversation_id, role, content, attachments, suggestions, actions, timestamp)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING message_id, role, content, attachments, suggestions, actions, timestamp
            """,
                (
                    message_id,
                    conversation_id,
                    role,
                    content,
                    json.dumps(attachments) if attachments else None,
                    json.dumps(suggestions) if suggestions else None,
                    json.dumps(actions) if actions else None,
                    now,
                ),
            )
            row = cursor.fetchone()
            return self._row_to_message_dict(row)

    def get_messages(self, conversation_id: str) -> list[dict]:
        """Get all messages in a conversation."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT message_id, role, content, attachments, suggestions, actions, timestamp
                FROM conversation_messages
                WHERE conversation_id = %s
                ORDER BY timestamp ASC
            """,
                (conversation_id,),
            )
            return [self._row_to_message_dict(row) for row in cursor.fetchall()]

    def end_conversation(self, conversation_id: str) -> bool:
        """Mark conversation as ended."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE conversations SET ended_at = %s 
                WHERE conversation_id = %s
            """,
                (datetime.now(timezone.utc), conversation_id),
            )
            return cursor.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        """Delete a conversation and all its messages."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM conversations WHERE conversation_id = %s", (conversation_id,))
            return cursor.rowcount > 0

    def _row_to_conversation_dict(self, row: dict) -> dict:
        """Convert database row to conversation dictionary."""
        return {
            "id": str(row["conversation_id"]),
            "userId": str(row["user_id"]),
            "context": row.get("context") or {},
            "startedAt": row["started_at"].isoformat() if row.get("started_at") else None,
            "endedAt": row["ended_at"].isoformat() if row.get("ended_at") else None,
            "messages": [],
        }

    def _row_to_message_dict(self, row: dict) -> dict:
        """Convert database row to message dictionary."""
        return {
            "id": str(row["message_id"]),
            "role": row["role"],
            "content": row["content"],
            "timestamp": row["timestamp"].isoformat() if row.get("timestamp") else None,
            "attachments": row.get("attachments"),
            "suggestions": row.get("suggestions"),
            "actions": row.get("actions"),
        }


class ScheduledOutfitModel:
    """
    Scheduled outfits for calendar functionality.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def schedule_outfit(
        self, user_id: str, outfit_id: str, date: str, occasion: str | None = None, notes: str | None = None
    ) -> dict:
        """Schedule an outfit for a date."""
        schedule_id = str(uuid.uuid4())

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO scheduled_outfits 
                (schedule_id, user_id, outfit_id, scheduled_date, occasion, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING schedule_id, outfit_id, scheduled_date, occasion, notes
            """,
                (schedule_id, user_id, outfit_id, date, occasion, notes),
            )
            row = cursor.fetchone()
            return {
                "id": str(row["schedule_id"]),
                "outfitId": str(row["outfit_id"]),
                "date": str(row["scheduled_date"]),
                "occasion": row["occasion"],
                "notes": row["notes"],
            }

    def get_scheduled_outfits(self, user_id: str, start_date: str, end_date: str) -> list[dict]:
        """Get scheduled outfits for a date range."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT schedule_id, outfit_id, scheduled_date, occasion, notes
                FROM scheduled_outfits
                WHERE user_id = %s 
                AND scheduled_date >= %s 
                AND scheduled_date <= %s
                ORDER BY scheduled_date ASC
            """,
                (user_id, start_date, end_date),
            )

            return [
                {
                    "id": str(row["schedule_id"]),
                    "outfitId": str(row["outfit_id"]),
                    "date": str(row["scheduled_date"]),
                    "occasion": row["occasion"],
                    "notes": row["notes"],
                }
                for row in cursor.fetchall()
            ]

    def delete_scheduled_outfit(self, schedule_id: str, user_id: str = None) -> bool:
        """Delete a scheduled outfit. If user_id is provided, only delete if owned by that user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "DELETE FROM scheduled_outfits WHERE schedule_id = %s AND user_id = %s", (schedule_id, user_id)
                )
            else:
                cursor.execute("DELETE FROM scheduled_outfits WHERE schedule_id = %s", (schedule_id,))
            return cursor.rowcount > 0


class StyleDNAModel:
    """
    User Style DNA management.
    Handles style embeddings and preferences from multiple sources (Pinterest, closet, manual).
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def get_style_dna(self, user_id: str) -> dict | None:
        """
        Get user's style DNA.

        Args:
            user_id: User ID

        Returns:
            Style DNA dict with embedding and preferences, or None if not found
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, embedding, style_preferences, color_preferences,
                       source, item_count, cluster_count, confidence,
                       last_synced_at, created_at, updated_at
                FROM user_style_dna WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()

            if not row:
                return None

            return {
                "userId": str(row["user_id"]),
                "embedding": row["embedding"],
                "stylePreferences": row["style_preferences"] or {},
                "colorPreferences": row["color_preferences"] or {},
                "source": row["source"],
                "itemCount": row["item_count"] or 0,
                "clusterCount": row["cluster_count"],
                "confidence": row["confidence"] or 0.0,
                "lastSyncedAt": row["last_synced_at"].isoformat() if row["last_synced_at"] else None,
                "createdAt": row["created_at"].isoformat() if row["created_at"] else None,
                "updatedAt": row["updated_at"].isoformat() if row["updated_at"] else None,
            }

    def update_style_dna(
        self,
        user_id: str,
        embedding: list[float] | None = None,
        style_preferences: dict | None = None,
        color_preferences: dict | None = None,
        source: str | None = None,
        item_count: int | None = None,
        cluster_count: int | None = None,
        confidence: float | None = None,
    ) -> dict:
        """
        Update user's style DNA.

        Args:
            user_id: User ID
            embedding: 512-dim style embedding vector
            style_preferences: Style preferences dict
            color_preferences: Color preferences dict
            source: Source of data ('manual', 'pinterest', 'closet', 'merged')
            item_count: Number of items/pins analyzed
            cluster_count: Number of style clusters
            confidence: Confidence score (0.0-1.0)

        Returns:
            Updated style DNA dict
        """
        updates = ["updated_at = NOW()"]
        params = []

        if embedding is not None:
            updates.append("embedding = %s")
            params.append(embedding)

        if style_preferences is not None:
            updates.append("style_preferences = %s")
            params.append(json.dumps(style_preferences))

        if color_preferences is not None:
            updates.append("color_preferences = %s")
            params.append(json.dumps(color_preferences))

        if source is not None:
            updates.append("source = %s")
            params.append(source)

        if item_count is not None:
            updates.append("item_count = %s")
            params.append(item_count)

        if cluster_count is not None:
            updates.append("cluster_count = %s")
            params.append(cluster_count)

        if confidence is not None:
            updates.append("confidence = %s")
            params.append(confidence)

        # Update last_synced_at if we're updating embedding or preferences
        if embedding is not None or style_preferences is not None or color_preferences is not None:
            updates.append("last_synced_at = NOW()")

        params.append(user_id)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # Try update first
            cursor.execute(
                f"""
                UPDATE user_style_dna SET {", ".join(updates)}
                WHERE user_id = %s
                RETURNING user_id, embedding, style_preferences, color_preferences,
                          source, item_count, cluster_count, confidence, 
                          last_synced_at, created_at, updated_at
            """,
                params,
            )

            row = cursor.fetchone()

            # If no row was updated, insert a new one
            if row is None:
                cursor.execute(
                    """
                    INSERT INTO user_style_dna (
                        user_id, embedding, style_preferences, color_preferences,
                        source, item_count, cluster_count, confidence
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING user_id, embedding, style_preferences, color_preferences,
                              source, item_count, cluster_count, confidence, 
                              last_synced_at, created_at, updated_at
                """,
                    (
                        user_id,
                        embedding,
                        json.dumps(style_preferences) if style_preferences else "{}",
                        json.dumps(color_preferences) if color_preferences else "{}",
                        source or "manual",
                        item_count or 0,
                        cluster_count or 0,
                        confidence or 0.0,
                    ),
                )
                row = cursor.fetchone()

            return {
                "userId": str(row["user_id"]),
                "embedding": row["embedding"],
                "stylePreferences": row["style_preferences"] or {},
                "colorPreferences": row["color_preferences"] or {},
                "source": row["source"],
                "itemCount": row["item_count"] or 0,
                "clusterCount": row["cluster_count"],
                "confidence": row["confidence"] or 0.0,
                "lastSyncedAt": row["last_synced_at"].isoformat() if row["last_synced_at"] else None,
                "createdAt": row["created_at"].isoformat() if row["created_at"] else None,
                "updatedAt": row["updated_at"].isoformat() if row["updated_at"] else None,
            }

    def merge_style_dna(
        self,
        user_id: str,
        new_embedding: list[float],
        new_preferences: dict,
        new_item_count: int,
        source: str = "pinterest",
    ) -> dict:
        """
        Merge new style DNA with existing (weighted by item count).

        This uses a weighted average approach where more items = more influence.
        For example, if user has 50 closet items analyzed and 100 Pinterest pins,
        the merged DNA will be 33% closet + 67% Pinterest.

        Args:
            user_id: User ID
            new_embedding: New 512-dim embedding to merge
            new_preferences: New preferences dict with 'style_preferences' and 'color_preferences'
            new_item_count: Number of items in new analysis
            source: Source of new data (default: 'pinterest')

        Returns:
            Merged style DNA dict
        """
        current = self.get_style_dna(user_id)

        # If no existing DNA or no existing embedding, just store the new one
        if not current or not current["embedding"]:
            return self.update_style_dna(
                user_id=user_id,
                embedding=new_embedding,
                style_preferences=new_preferences.get("style_preferences", {}),
                color_preferences=new_preferences.get("color_preferences", {}),
                source=source,
                item_count=new_item_count,
                cluster_count=new_preferences.get("cluster_count"),
                confidence=min(1.0, new_item_count / 50.0),  # Confidence based on sample size
            )

        # Merge embeddings weighted by item count
        import json

        import numpy as np

        current_count = current["itemCount"] or 0
        total_count = current_count + new_item_count

        current_weight = current_count / total_count if total_count > 0 else 0
        new_weight = new_item_count / total_count if total_count > 0 else 1

        # Convert to numpy arrays for easier math
        # Handle different embedding formats (string, list, or already an array)
        current_embedding_data = current["embedding"]
        if isinstance(current_embedding_data, str):
            current_embedding_data = json.loads(current_embedding_data)
        current_emb = np.array(current_embedding_data, dtype=np.float64)
        new_emb = np.array(new_embedding, dtype=np.float64)

        # Weighted average
        merged_embedding = (current_emb * current_weight + new_emb * new_weight).tolist()

        # Merge preferences (favor newer data for semantic fields)
        merged_style = {**current["stylePreferences"], **new_preferences.get("style_preferences", {})}
        merged_colors = {**current["colorPreferences"], **new_preferences.get("color_preferences", {})}

        # Update with merged data
        return self.update_style_dna(
            user_id=user_id,
            embedding=merged_embedding,
            style_preferences=merged_style,
            color_preferences=merged_colors,
            source="merged",  # Indicate this is a merged result
            item_count=total_count,
            cluster_count=new_preferences.get("cluster_count"),
            confidence=min(1.0, total_count / 50.0),
        )

    def delete_style_dna(self, user_id: str) -> bool:
        """
        Delete user's style DNA (reset to defaults).

        Args:
            user_id: User ID

        Returns:
            True if deleted, False if not found
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE user_style_dna
                SET embedding = NULL,
                    style_preferences = '{}',
                    color_preferences = '{}',
                    source = 'manual',
                    item_count = 0,
                    cluster_count = NULL,
                    confidence = 0.0,
                    last_synced_at = NULL,
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (user_id,),
            )
            return cursor.rowcount > 0


# =============================================================================
# Pinterest Connection Model
# =============================================================================


class PinterestConnectionModel:
    """
    Manages persistent Pinterest OAuth connections.
    Stores tokens for future sync (replaces one-time-use token discard pattern).
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def upsert_connection(
        self,
        user_id: str,
        access_token: str,
        refresh_token: str | None = None,
        token_expires_at: datetime | None = None,
        pinterest_user_id: str | None = None,
        pinterest_username: str | None = None,
    ) -> dict | None:
        """Create or update a Pinterest connection for a user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO pinterest_connections
                    (user_id, access_token, refresh_token, token_expires_at,
                     pinterest_user_id, pinterest_username, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (user_id) DO UPDATE SET
                    access_token = EXCLUDED.access_token,
                    refresh_token = COALESCE(EXCLUDED.refresh_token, pinterest_connections.refresh_token),
                    token_expires_at = EXCLUDED.token_expires_at,
                    pinterest_user_id = COALESCE(EXCLUDED.pinterest_user_id, pinterest_connections.pinterest_user_id),
                    pinterest_username = COALESCE(EXCLUDED.pinterest_username, pinterest_connections.pinterest_username),
                    updated_at = NOW()
                RETURNING connection_id, user_id, onboarding_status, onboarding_completed
            """,
                (user_id, access_token, refresh_token, token_expires_at, pinterest_user_id, pinterest_username),
            )
            row = cursor.fetchone()
            conn.commit()
            if row:
                return {
                    "connection_id": str(row["connection_id"]),
                    "user_id": str(row["user_id"]),
                    "onboarding_status": row["onboarding_status"],
                    "onboarding_completed": row["onboarding_completed"],
                }
            return None

    def get_connection(self, user_id: str) -> dict | None:
        """Get the Pinterest connection for a user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM pinterest_connections WHERE user_id = %s
            """,
                (user_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "connection_id": str(row["connection_id"]),
                "user_id": str(row["user_id"]),
                "pinterest_user_id": row["pinterest_user_id"],
                "pinterest_username": row["pinterest_username"],
                "access_token": row["access_token"],
                "refresh_token": row["refresh_token"],
                "token_expires_at": row["token_expires_at"].isoformat() if row["token_expires_at"] else None,
                "onboarding_completed": row["onboarding_completed"],
                "onboarding_status": row["onboarding_status"],
                "pins_scanned_count": row["pins_scanned_count"],
                "last_synced_at": row["last_synced_at"].isoformat() if row["last_synced_at"] else None,
                "sync_enabled": row["sync_enabled"],
                "mira_board_id": row.get("mira_board_id"),
                "last_sync_error": row.get("last_sync_error"),
            }

    def update_onboarding_status(
        self,
        user_id: str,
        status: str,
        pins_scanned_count: int | None = None,
        failure_reason: str | None = None,
    ) -> bool:
        """Update onboarding status ('pending', 'scanning', 'complete', 'failed').

        Args:
            failure_reason: On failure, stores the reason in last_sync_error.
                            On scanning/complete, clears last_sync_error.
                            Values: 'insufficient_scopes' | 'board_deleted' | 'api_error' | None
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            updates = ["onboarding_status = %s", "updated_at = NOW()"]
            params: list = [status]

            if status == "complete":
                updates.append("onboarding_completed = TRUE")
                updates.append("last_synced_at = NOW()")
                updates.append("last_sync_error = NULL")

            if status == "scanning":
                updates.append("last_sync_error = NULL")

            if status == "failed" and failure_reason:
                updates.append("last_sync_error = %s")
                params.append(failure_reason)

            if pins_scanned_count is not None:
                updates.append("pins_scanned_count = %s")
                params.append(pins_scanned_count)

            params.append(user_id)
            cursor.execute(
                f"UPDATE pinterest_connections SET {', '.join(updates)} WHERE user_id = %s",
                params,
            )
            conn.commit()
            return cursor.rowcount > 0

    def update_mira_board(self, user_id: str, mira_board_id: str | None) -> bool:
        """Store (or clear) the Eura Style board ID (column retains legacy 'mira_board_id' name)."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE pinterest_connections
                SET mira_board_id = %s, updated_at = NOW()
                WHERE user_id = %s
            """,
                (mira_board_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def update_token(
        self,
        user_id: str,
        access_token: str,
        refresh_token: str | None = None,
        token_expires_at: datetime | None = None,
    ) -> bool:
        """Update stored OAuth tokens after a refresh."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE pinterest_connections
                SET access_token = %s,
                    refresh_token = COALESCE(%s, refresh_token),
                    token_expires_at = %s,
                    updated_at = NOW()
                WHERE user_id = %s
            """,
                (access_token, refresh_token, token_expires_at, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_connection(self, user_id: str) -> bool:
        """Delete a Pinterest connection (on disconnect)."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM pinterest_connections WHERE user_id = %s",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount > 0


# =============================================================================
# Pinterest Board Scan Model
# =============================================================================


class PinterestBoardScanModel:
    """Tracks per-board scan records during Pinterest onboarding."""

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def create_scan(
        self,
        user_id: str,
        board_id: str,
        board_name: str | None = None,
        fashion_confidence: float | None = None,
        pins_scanned: int = 0,
        pins_failed: int = 0,
    ) -> str | None:
        """Record a board scan. Returns scan_id."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO pinterest_board_scans
                    (user_id, board_id, board_name, fashion_confidence, pins_scanned, pins_failed)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING scan_id
            """,
                (user_id, board_id, board_name, fashion_confidence, pins_scanned, pins_failed),
            )
            row = cursor.fetchone()
            conn.commit()
            return str(row["scan_id"]) if row else None

    def get_scans_for_user(self, user_id: str) -> list[dict]:
        """Get all board scans for a user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM pinterest_board_scans
                WHERE user_id = %s ORDER BY scanned_at DESC
            """,
                (user_id,),
            )
            return [
                {
                    "scan_id": str(row["scan_id"]),
                    "board_id": row["board_id"],
                    "board_name": row["board_name"],
                    "fashion_confidence": row["fashion_confidence"],
                    "pins_scanned": row["pins_scanned"],
                    "pins_failed": row["pins_failed"],
                    "scanned_at": row["scanned_at"].isoformat() if row["scanned_at"] else None,
                }
                for row in cursor.fetchall()
            ]

    def delete_scans_for_user(self, user_id: str) -> int:
        """Delete all board scans for a user (on disconnect). Returns rows deleted."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM pinterest_board_scans WHERE user_id = %s",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount


# =============================================================================
# Style Signal Model
# =============================================================================

SIGNAL_CAP_PER_USER = 50


class StyleSignalModel:
    """
    Manages individual style signals (reference pins / uploaded images).
    Each signal stores GPT-4V-extracted attributes and a compressed thumbnail.
    Capped at 50 signals per user across all sources.
    """

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def create_signal(
        self,
        user_id: str,
        source: str,
        attributes: dict,
        thumbnail: bytes | None = None,
        pin_id: str | None = None,
    ) -> dict | None:
        """
        Create a style signal. Returns None if the user is at the 50-signal cap.
        Source must be 'pinterest' or 'upload'.
        """
        with self.db.get_connection() as conn:
            cursor = conn.cursor()

            # Check cap
            cursor.execute(
                "SELECT COUNT(*) FROM style_signals WHERE user_id = %s",
                (user_id,),
            )
            count = cursor.fetchone()["count"]
            if count >= SIGNAL_CAP_PER_USER:
                return None  # Cap reached

            # Dedup: skip if this pin_id already exists for this user
            if pin_id:
                cursor.execute(
                    "SELECT signal_id FROM style_signals WHERE user_id = %s AND pin_id = %s",
                    (user_id, pin_id),
                )
                if cursor.fetchone():
                    return None  # Already exists

            cursor.execute(
                """
                INSERT INTO style_signals (user_id, source, pin_id, attributes, thumbnail)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING signal_id, created_at
            """,
                (user_id, source, pin_id, json.dumps(attributes), thumbnail),
            )
            row = cursor.fetchone()
            conn.commit()
            if row:
                return {
                    "signal_id": str(row["signal_id"]),
                    "source": source,
                    "pin_id": pin_id,
                    "attributes": attributes,
                    "created_at": row["created_at"].isoformat(),
                }
            return None

    def get_signals_for_user(self, user_id: str, include_thumbnail: bool = True) -> list[dict]:
        """Get all signals for a user, ordered newest first."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cols = "signal_id, user_id, source, pin_id, attributes, created_at"
            if include_thumbnail:
                cols += ", thumbnail"
            cursor.execute(
                f"SELECT {cols} FROM style_signals WHERE user_id = %s ORDER BY created_at DESC",
                (user_id,),
            )
            results = []
            for row in cursor.fetchall():
                signal = {
                    "signal_id": str(row["signal_id"]),
                    "source": row["source"],
                    "pin_id": row["pin_id"],
                    "attributes": row["attributes"]
                    if isinstance(row["attributes"], dict)
                    else json.loads(row["attributes"]),
                    "created_at": row["created_at"].isoformat(),
                }
                if include_thumbnail and row.get("thumbnail"):
                    import base64

                    signal["thumbnail"] = f"data:image/jpeg;base64,{base64.b64encode(row['thumbnail']).decode()}"
                results.append(signal)
            return results

    def count_signals_for_user(self, user_id: str) -> int:
        """Count total signals for a user."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM style_signals WHERE user_id = %s",
                (user_id,),
            )
            return cursor.fetchone()["count"]

    def get_signals_by_source(self, user_id: str, source: str) -> list[dict]:
        """Get signals filtered by source ('pinterest_onboard' or 'upload')."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT signal_id, source, pin_id, attributes, created_at
                FROM style_signals
                WHERE user_id = %s AND source = %s
                ORDER BY created_at DESC
            """,
                (user_id, source),
            )
            return [
                {
                    "signal_id": str(row["signal_id"]),
                    "source": row["source"],
                    "pin_id": row["pin_id"],
                    "attributes": row["attributes"]
                    if isinstance(row["attributes"], dict)
                    else json.loads(row["attributes"]),
                    "created_at": row["created_at"].isoformat(),
                }
                for row in cursor.fetchall()
            ]

    def update_pin_id(self, user_id: str, signal_id: str, new_pin_id: str) -> bool:
        """Update a signal's pin_id (e.g. after seeding to Eura board). Returns True if updated."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE style_signals SET pin_id = %s WHERE signal_id = %s AND user_id = %s",
                (new_pin_id, signal_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_signal(self, user_id: str, signal_id: str) -> bool:
        """Delete a specific signal. Returns True if deleted."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM style_signals WHERE signal_id = %s AND user_id = %s",
                (signal_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_signals_by_source(self, user_id: str, source: str) -> int:
        """Delete all signals for a user with a given source. Returns count deleted."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM style_signals WHERE user_id = %s AND source = %s",
                (user_id, source),
            )
            conn.commit()
            return cursor.rowcount


class UserMemoryModel:
    """
    Persistent cross-session memory for Eura.
    Stores preferences, events, feedback patterns, and facts learned from conversations.
    """

    VALID_TYPES = ("preference", "event", "feedback", "fact")
    VALID_SOURCES = ("conversation", "fit_prompt", "rejection_pattern", "explicit", "onboarding")

    def __init__(self, db: ClosetDatabase | None = None):
        self.db = db or ClosetDatabase()

    def add_memory(
        self,
        user_id: str,
        memory_type: str,
        content: str,
        source: str,
        confidence: float = 1.0,
        metadata: dict | None = None,
    ) -> dict | None:
        """
        Add a memory for a user. Upserts on (user_id, memory_type, content hash)
        to avoid duplicates — updates confidence and metadata if the memory exists.
        """
        if memory_type not in self.VALID_TYPES:
            raise ValueError(f"Invalid memory_type '{memory_type}'. Must be one of: {self.VALID_TYPES}")
        if source not in self.VALID_SOURCES:
            raise ValueError(f"Invalid source '{source}'. Must be one of: {self.VALID_SOURCES}")

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_memories (user_id, memory_type, content, source, confidence, metadata)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, memory_type, md5(content))
                DO UPDATE SET
                    confidence = GREATEST(user_memories.confidence, EXCLUDED.confidence),
                    metadata = COALESCE(EXCLUDED.metadata, user_memories.metadata),
                    updated_at = NOW()
                RETURNING id, user_id, memory_type, content, source, confidence, metadata, created_at, updated_at
            """,
                (
                    user_id,
                    memory_type,
                    content,
                    source,
                    confidence,
                    json.dumps(metadata) if metadata else None,
                ),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_dict(row)

    def get_memories(
        self,
        user_id: str,
        memory_type: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Get user memories, optionally filtered by type. Ordered by confidence desc, then recency."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if memory_type:
                cursor.execute(
                    """
                    SELECT id, user_id, memory_type, content, source, confidence, metadata, created_at, updated_at
                    FROM user_memories
                    WHERE user_id = %s AND memory_type = %s
                    ORDER BY confidence DESC, updated_at DESC
                    LIMIT %s
                """,
                    (user_id, memory_type, limit),
                )
            else:
                cursor.execute(
                    """
                    SELECT id, user_id, memory_type, content, source, confidence, metadata, created_at, updated_at
                    FROM user_memories
                    WHERE user_id = %s
                    ORDER BY confidence DESC, updated_at DESC
                    LIMIT %s
                """,
                    (user_id, limit),
                )
            return [self._row_to_dict(row) for row in cursor.fetchall()]

    def get_memory_context_block(self, user_id: str, limit: int = 20) -> str:
        """
        Format user memories as a context block for LLM system prompt injection.
        Automatically prunes expired events (event_date in the past).
        Returns empty string if no memories exist.
        """
        memories = self.get_memories(user_id, limit=limit)
        if not memories:
            return ""

        today = datetime.now(timezone.utc).date()
        expired_ids = []
        active_memories = []

        for m in memories:
            # Auto-expire events whose date has passed
            if m["memory_type"] == "event" and m.get("metadata"):
                event_date_str = m["metadata"].get("event_date") if isinstance(m["metadata"], dict) else None
                if event_date_str:
                    try:
                        event_date = datetime.strptime(event_date_str, "%Y-%m-%d").date()
                        if event_date < today:
                            expired_ids.append(m["id"])
                            continue
                    except (ValueError, TypeError):
                        pass
            active_memories.append(m)

        # Clean up expired events
        if expired_ids:
            try:
                with self.db.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "DELETE FROM user_memories WHERE id = ANY(%s)",
                        (expired_ids,),
                    )
            except Exception:
                pass  # Non-critical — will be cleaned next time

        if not active_memories:
            return ""

        lines = []
        by_type: dict[str, list[str]] = {}
        for m in active_memories:
            by_type.setdefault(m["memory_type"], []).append(m["content"])

        if by_type.get("fact"):
            lines.append("About this user:")
            for fact in by_type["fact"][:5]:
                lines.append(f"  - {fact}")

        if by_type.get("preference"):
            lines.append("Style preferences:")
            for pref in by_type["preference"][:8]:
                lines.append(f"  - {pref}")

        if by_type.get("event"):
            lines.append("Upcoming events:")
            for event in by_type["event"][:5]:
                lines.append(f"  - {event}")

        if by_type.get("feedback"):
            lines.append("Past feedback:")
            for fb in by_type["feedback"][:5]:
                lines.append(f"  - {fb}")

        return "\n".join(lines)

    def update_memory(
        self,
        memory_id: str,
        user_id: str,
        content: str | None = None,
        confidence: float | None = None,
        metadata: dict | None = None,
    ) -> dict | None:
        """Update an existing memory's content, confidence, or metadata."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            sets = ["updated_at = NOW()"]
            params: list = []
            if content is not None:
                sets.append("content = %s")
                params.append(content)
            if confidence is not None:
                sets.append("confidence = %s")
                params.append(confidence)
            if metadata is not None:
                sets.append("metadata = %s")
                params.append(json.dumps(metadata))

            if len(sets) == 1:
                return None  # Nothing to update

            params.extend([memory_id, user_id])
            cursor.execute(
                f"""
                UPDATE user_memories
                SET {", ".join(sets)}
                WHERE id = %s AND user_id = %s
                RETURNING id, user_id, memory_type, content, source, confidence, metadata, created_at, updated_at
            """,
                params,
            )
            row = cursor.fetchone()
            return self._row_to_dict(row) if row else None

    def delete_memory(self, memory_id: str, user_id: str) -> bool:
        """Delete a specific memory. Returns True if deleted."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM user_memories WHERE id = %s AND user_id = %s",
                (memory_id, user_id),
            )
            return cursor.rowcount > 0

    def delete_memories_by_type(self, user_id: str, memory_type: str) -> int:
        """Delete all memories of a given type for a user. Returns count deleted."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM user_memories WHERE user_id = %s AND memory_type = %s",
                (user_id, memory_type),
            )
            return cursor.rowcount

    @staticmethod
    def _row_to_dict(row) -> dict:
        return {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "memory_type": row["memory_type"],
            "content": row["content"],
            "source": row["source"],
            "confidence": row["confidence"],
            "metadata": row["metadata"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
            "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        }
