"""
Fashion knowledge layer — file-based store, context-aware selector, brand graph.

Phase 2 infrastructure. See `docs/plans/EURA_IMPLEMENTATION_PLAN.md` §2 for the
architectural spec. The center-of-gravity moat: stylist-level conditional
reasoning that doesn't live in public LLM training data.
"""

from services.fashion.brand_graph import BrandGraph, get_brand_graph
from services.fashion.knowledge_selector import select_knowledge
from services.fashion.knowledge_store import get_entries, reload_entries

__all__ = [
    "BrandGraph",
    "get_brand_graph",
    "get_entries",
    "reload_entries",
    "select_knowledge",
]
