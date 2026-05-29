"""
Round 9 verification — for each section A input, capture the intent the
classifier picks AND the `has_fashion_knowledge` flag from the
prompt_assembly pipeline line.

Confirms that suppressing Tavily (Round 9) doesn't silently silence the
curated POV too — has_fashion_knowledge=True means the curated gorpcore /
quiet luxury entries actually reached Haiku via RELEVANT STYLING KNOWLEDGE.
has_fashion_knowledge=False would mean Round 9 made the failure worse:
Tavily off AND curated off.

Usage:
    cd backend && python tests/round9_prompt_assembly_probe.py

Requires OPENAI_API_KEY (for the gpt-4o-mini intent classifier — no
Anthropic call is made).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_env_from_dotenv() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


_load_env_from_dotenv()
# Force enrichment off so we observe pure curated behavior (Round 9's claim).
os.environ["EURA_WEB_ENRICHMENT_ENABLED"] = "false"

from controller.eura_persona import get_system_prompt  # noqa: E402
from controller.intent_classifier import classify_intents  # noqa: E402

INPUTS = [
    "what is gorpcore",
    "what is quiet luxury",
]


def _make_realistic_context(transcript: str, primary_intent: str) -> dict:
    """Mirror what _build_coaching_context produces minus the live data —
    no DB or memory, just enough shape for the knowledge selector to run.
    _primary_intent is the key the selector reads (Round 2 fix)."""
    return {
        "camera_active": False,
        "occasion": None,
        "weather": "mild",
        "current_season": "spring",
        "user_color_season": None,
        "cv_output": [],
        "closet_matched": [],
        "cold_identified": False,
        "aesthetic_fingerprint": {},
        "color_palette": {},
        "gender_preference": None,
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": [],
        "last_session_summary": None,
        "taste_ledger": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "current_state": "idle",
        "context_gaps": "None",
        "transcript": transcript,
        "_primary_intent": primary_intent,
    }


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if "[PIPELINE] stage=" in msg:
            self.records.append(msg)


async def _classify(transcript: str) -> str:
    """Returns the primary intent label gpt-4o-mini chose."""
    intents = await classify_intents(
        user_input=transcript,
        conversation_history=[],
        pending_clarification=None,
        current_flow="idle",
    )
    return intents[0]["intent"] if intents else "unclear"


def _extract_field(line: str, key: str) -> str:
    m = re.search(rf"{re.escape(key)}=([^\s|]+)", line)
    return m.group(1) if m else "?"


async def main() -> int:
    cap = _Capture()
    cap.setLevel(logging.INFO)
    for name in ("controller.intent_classifier", "controller.eura_persona", "services.fashion.knowledge_selector"):
        log = logging.getLogger(name)
        log.setLevel(logging.INFO)
        log.addHandler(cap)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    print(f"\n{'INPUT':<28} | {'intent':<22} | knowledge_select | prompt_assembly has_fashion_knowledge")
    print("-" * 110)
    for transcript in INPUTS:
        cap.records.clear()
        # 1. classify
        intent = await _classify(transcript)
        # 2. build the coaching prompt (triggers knowledge_select + prompt_assembly logs)
        ctx = _make_realistic_context(transcript, primary_intent=intent)
        # Pick a reasonable handler. fashion_question / general_chat both
        # delegate to build_coaching_prompt; the gate is _primary_intent in
        # the ctx, not the handler.
        get_system_prompt(intent if intent != "unclear" else "general_chat", modality="text", coaching_context=ctx)

        # 3. find the relevant pipeline lines
        knowledge_line = next((r for r in cap.records if "stage=knowledge_select" in r), "(none)")
        assembly_line = next((r for r in cap.records if "stage=prompt_assembly" in r), "(none)")

        entries = _extract_field(knowledge_line, "entries")
        rules_match = re.search(r"rules=(\[[^\]]*\])", knowledge_line)
        rules = rules_match.group(1) if rules_match else "?"
        has_knowledge = _extract_field(assembly_line, "has_fashion_knowledge")

        print(f"{transcript:<28} | {intent:<22} | entries={entries:<3}        | has_fashion_knowledge={has_knowledge}")
        if rules != "[]" and rules != "?":
            print(f"    selected rules: {rules}")
    return 0


if __name__ == "__main__":
    if not os.getenv("OPENAI_API_KEY"):
        print("ERROR: OPENAI_API_KEY not set", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(asyncio.run(main()))
