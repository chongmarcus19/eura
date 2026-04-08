"""
Scheduling handler mixin — schedule outfit, check schedule, date parsing, multi-outfit detection.
Covers outfit scheduling, natural date parsing, and multi-outfit detection.
"""

import logging
import re

logger = logging.getLogger(__name__)


class SchedulingHandlersMixin:
    """Mixin providing scheduling handler methods for MiraController."""

    async def _handle_schedule_outfit(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "Save this for Saturday", "Schedule this for my interview Tuesday"

        Schedules the current outfit to a date using the existing scheduled_outfits table.
        """
        from api.models import ScheduledOutfitModel

        current_outfit = self.state.last_suggested_outfit
        if not current_outfit:
            return {"response": "I don't have an outfit to schedule. Want me to create one first?", "data": None}

        outfit_id = current_outfit.get("outfit_id")
        if not outfit_id:
            return {"response": "This outfit hasn't been saved yet. Want me to save it first?", "data": None}

        # Parse the date from params or user input
        schedule_date_str = params.get("schedule_date", "")
        parsed_date = self._parse_natural_date(schedule_date_str or user_input)

        if not parsed_date:
            return {"response": "What date should I schedule this for?", "data": {"awaiting": "schedule_date"}}

        occasion = params.get("occasion", context.get("occasion", ""))

        try:
            model = ScheduledOutfitModel(db=self.db)
            result = model.schedule_outfit(
                user_id=self.user_id,
                outfit_id=outfit_id,
                date=parsed_date.isoformat(),
                occasion=occasion,
                notes="Scheduled via conversation",
            )
            day_name = parsed_date.strftime("%A, %B %d")
            return {
                "response": f"Done \u2014 I've saved this outfit for {day_name}. You'll see it in your calendar.",
                "data": {"scheduled": result, "date": parsed_date.isoformat()},
            }
        except Exception as e:
            logger.error(f"Failed to schedule outfit: {e}")
            return {"response": "I couldn't schedule that outfit. Want to try again?", "data": None}

    async def _handle_check_schedule(self, params: dict, user_input: str, context: dict) -> dict:
        """
        Handle: "What am I wearing Friday?", "Show me my week"
        """
        from api.models import ScheduledOutfitModel

        schedule_date_str = params.get("schedule_date", "")
        target_date = self._parse_natural_date(schedule_date_str or user_input)

        model = ScheduledOutfitModel(db=self.db)

        if target_date:
            # Single day query
            from datetime import timedelta

            outfits = model.get_scheduled_outfits(
                user_id=self.user_id,
                start_date=target_date.isoformat(),
                end_date=target_date.isoformat(),
            )
            day_name = target_date.strftime("%A, %B %d")
            if not outfits:
                return {
                    "response": f"Nothing scheduled for {day_name} yet. Want me to put something together?",
                    "data": None,
                }
            outfit = outfits[0]
            occasion_text = f" for {outfit.get('occasion')}" if outfit.get("occasion") else ""
            return {
                "response": f"For {day_name}{occasion_text}, you have an outfit planned. Here it is.",
                "data": {"scheduled_outfits": outfits},
            }
        else:
            # Week view
            from datetime import date, timedelta

            today = date.today()
            end = today + timedelta(days=7)
            outfits = model.get_scheduled_outfits(
                user_id=self.user_id,
                start_date=today.isoformat(),
                end_date=end.isoformat(),
            )
            if not outfits:
                return {
                    "response": "You don't have any outfits scheduled this week. Want me to help plan some?",
                    "data": None,
                }
            days = [o.get("date", o.get("scheduled_date", "")) for o in outfits]
            return {
                "response": f"You have {len(outfits)} outfit{'s' if len(outfits) > 1 else ''} planned this week. Here's what's coming up.",
                "data": {"scheduled_outfits": outfits},
            }

    def _detect_multi_outfit_count(self, text: str) -> int | None:
        """
        Detect if user is requesting multiple outfits and how many.
        Returns count (2-5) or None for single outfit.
        """
        text_lower = text.lower()

        # Explicit number: "give me 3 options", "make 2 outfits"
        num_match = re.search(r"(\d+)\s*(?:options?|outfits?|looks?|choices?|suggestions?)", text_lower)
        if num_match:
            return min(max(int(num_match.group(1)), 1), 5)

        # Word numbers: "a couple", "a few", "some", "several"
        if any(w in text_lower for w in ["a couple", "couple of"]):
            return 2
        if any(w in text_lower for w in ["a few", "few options", "few outfits", "few looks"]):
            return 3
        if any(w in text_lower for w in ["some options", "some outfits", "some looks", "several"]):
            return 3
        if "multiple" in text_lower:
            return 3

        # Bare plural with generation verb: "make me outfits", "show me looks",
        # "give me options", "create some looks", "I want alternatives"
        # Requires a generation/request verb to avoid false positives like
        # "what are my options" or "I like these looks"
        _GEN_VERBS = r"\b(?:make|create|generate|show|give|get|want|need|pick|find)\b"
        _PLURAL_NOUNS = r"\b(?:outfits|looks|options|alternatives)\b"
        if re.search(_GEN_VERBS + r".*" + _PLURAL_NOUNS, text_lower) or re.search(
            _PLURAL_NOUNS + r".*" + _GEN_VERBS, text_lower
        ):
            return 3

        return None

    def _parse_natural_date(self, text: str):
        """
        Parse natural language dates like 'Saturday', 'next Tuesday', 'March 15', 'the 15th'.
        Returns a date object or None.
        """
        from datetime import date, timedelta

        if not text:
            return None

        text_lower = text.lower().strip()
        today = date.today()

        # Day of week names
        day_names = {
            "monday": 0,
            "tuesday": 1,
            "wednesday": 2,
            "thursday": 3,
            "friday": 4,
            "saturday": 5,
            "sunday": 6,
            "mon": 0,
            "tue": 1,
            "tues": 1,
            "wed": 2,
            "thu": 3,
            "thur": 3,
            "fri": 4,
            "sat": 5,
            "sun": 6,
        }

        # "today" / "tomorrow"
        if "today" in text_lower:
            return today
        if "tomorrow" in text_lower:
            return today + timedelta(days=1)

        # "next [day]" or just "[day]" — find next occurrence
        # Full names match anywhere; abbreviations (3-4 chars) require scheduling
        # context to avoid false positives ("I sat down" -> Saturday, "sun is out" -> Sunday)
        _SCHED_CTX = r"(?:on|for|this|next|schedule|plan)\s+"
        for name, dow in day_names.items():
            if len(name) <= 4:
                pattern = _SCHED_CTX + re.escape(name) + r"\b"
            else:
                pattern = r"\b" + re.escape(name) + r"\b"
            if re.search(pattern, text_lower):
                days_ahead = dow - today.weekday()
                if days_ahead <= 0:
                    days_ahead += 7
                return today + timedelta(days=days_ahead)

        # "March 15", "march 15th", "3/15"
        month_names = {
            "january": 1,
            "february": 2,
            "march": 3,
            "april": 4,
            "may": 5,
            "june": 6,
            "july": 7,
            "august": 8,
            "september": 9,
            "october": 10,
            "november": 11,
            "december": 12,
            "jan": 1,
            "feb": 2,
            "mar": 3,
            "apr": 4,
            "jun": 6,
            "jul": 7,
            "aug": 8,
            "sep": 9,
            "oct": 10,
            "nov": 11,
            "dec": 12,
        }
        for mname, mnum in month_names.items():
            match = re.search(rf"{mname}\s+(\d{{1,2}})", text_lower)
            if match:
                day = int(match.group(1))
                year = today.year
                try:
                    d = date(year, mnum, day)
                    if d < today:
                        d = date(year + 1, mnum, day)
                    return d
                except ValueError:
                    pass

        # "the 15th", "on the 20th"
        ordinal_match = re.search(r"(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)", text_lower)
        if ordinal_match:
            day = int(ordinal_match.group(1))
            try:
                d = date(today.year, today.month, day)
                if d < today:
                    # Next month
                    month = today.month + 1
                    year = today.year
                    if month > 12:
                        month = 1
                        year += 1
                    d = date(year, month, day)
                return d
            except ValueError:
                pass

        # YYYY-MM-DD format
        iso_match = re.search(r"(\d{4})-(\d{2})-(\d{2})", text_lower)
        if iso_match:
            try:
                from datetime import date as _date

                return _date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
            except ValueError:
                pass

        return None
