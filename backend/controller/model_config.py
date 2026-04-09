"""
Centralized, env-configurable model constants for all new coaching logic.

All new code imports from here instead of hardcoding model strings.
When N11.2/N11.3 ship Mistral Small / Gemini Flash, this becomes
an env var change, not a code change.

Existing code (e.g., INTENT_MODEL in intent_classifier.py) keeps its own
env var for backwards compat — this module covers NEW services only.
"""

import os

# Full coaching responses (outfit reads, fashion questions, generation narration)
COACHING_MODEL = os.getenv("COACHING_MODEL", "gpt-4o")

# Lightweight extraction tasks (conversational entries, taste signals)
EXTRACTION_MODEL = os.getenv("EXTRACTION_MODEL", "gpt-4o-mini")

# Session distillation (post-session summary compression)
DISTILLATION_MODEL = os.getenv("DISTILLATION_MODEL", "gpt-4o-mini")

# Session memory embeddings (Tier 2 retrieval) — general-purpose, NOT FashionCLIP
MEMORY_EMBEDDING_MODEL = os.getenv("MEMORY_EMBEDDING_MODEL", "text-embedding-3-small")
MEMORY_EMBEDDING_DIM = 1536  # text-embedding-3-small output dimension
