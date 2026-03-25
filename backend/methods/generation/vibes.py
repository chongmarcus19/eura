"""Vibe matching subsystem — embedding-based vibe similarity using FashionCLIP."""

import logging
import threading as _threading

import numpy as np

from services.computer_vision import load_fashionclip_model, generate_text_embedding

logger = logging.getLogger(__name__)

# ── Embedding-based vibe matching (Issue #22) ────────────────────────────
# Pre-compute FashionCLIP text embeddings for canonical vibe terms.
# Loaded lazily on first use to avoid slowing startup.
_CANONICAL_VIBES = [
    'elegant', 'romantic', 'polished', 'casual', 'classic', 'sporty',
    'edgy', 'bohemian', 'minimalist', 'cozy', 'colorful', 'vibrant',
    'fun', 'bold', 'playful', 'chill', 'dressy', 'effortless', 'preppy',
    'streetwear', 'chic', 'rugged', 'feminine', 'masculine', 'retro',
    'glam', 'loungy', 'sophisticated', 'urban', 'artsy',
    # Breadth fix 4: cover gaps for date/mood/expression aesthetics
    'sexy', 'sultry', 'confident', 'powerful', 'professional', 'modest',
]
_VIBE_EMBEDDINGS: dict | None = None  # {vibe_name: np.ndarray(512,)}
_VIBE_EXTRAS: dict = {}  # Non-canonical vibes cached on the fly (capped)
_VIBE_EXTRAS_MAX = 200   # Cap non-canonical cache to prevent unbounded growth
_VIBE_LOCK = _threading.Lock()

# Override map: known-incompatible vibe pairs that FashionCLIP's text encoder
# scores too high due to co-occurrence in product captions. Returns 0.0 for
# these pairs regardless of embedding similarity.
# See: backend/reports/vibe_embedding_analysis_2026_03_16.md
_VIBE_INCOMPATIBLE = {
    # --- Formality clashes ---
    frozenset({'casual', 'dressy'}),        # 0.895 — near-opposites in outfit context
    frozenset({'casual', 'polished'}),       # relaxed ≠ put-together
    frozenset({'casual', 'elegant'}),       # relaxed ≠ refined
    frozenset({'loungy', 'dressy'}),        # 0.829 — loungewear ≠ elevated
    frozenset({'loungy', 'polished'}),       # loungewear ≠ put-together
    frozenset({'loungy', 'elegant'}),       # loungewear ≠ refined
    frozenset({'chill', 'polished'}),        # relaxed ≠ put-together
    frozenset({'chill', 'dressy'}),         # relaxed ≠ elevated
    frozenset({'chill', 'elegant'}),        # relaxed ≠ refined
    frozenset({'effortless', 'glam'}),      # understated ≠ statement

    # --- Athletic vs. elevated ---
    frozenset({'sporty', 'glam'}),          # 0.766 — athletic ≠ glamorous
    frozenset({'sporty', 'dressy'}),        # 0.796 — athletic ≠ elevated
    frozenset({'sporty', 'elegant'}),       # 0.749 — athletic ≠ refined
    frozenset({'sporty', 'romantic'}),      # athletic ≠ soft/delicate
    frozenset({'sporty', 'polished'}),      # athletic ≠ put-together
    frozenset({'sporty', 'sophisticated'}), # athletic ≠ refined

    # --- Rugged/utility vs. refined ---
    frozenset({'rugged', 'glam'}),          # 0.718 — utility ≠ glamorous
    frozenset({'rugged', 'romantic'}),      # 0.726 — tough ≠ soft/delicate
    frozenset({'rugged', 'elegant'}),       # tough ≠ refined
    frozenset({'rugged', 'dressy'}),        # tough ≠ elevated
    frozenset({'rugged', 'chic'}),          # tough ≠ polished

    # --- Soft vs. hard ---
    frozenset({'cozy', 'edgy'}),            # 0.821 — knitwear ≠ leather/punk
    frozenset({'romantic', 'edgy'}),        # soft ≠ hard

    # --- Gendered opposites ---
    frozenset({'feminine', 'masculine'}),   # 0.803 — opposite styling directions

    # --- Maximal vs. minimal ---
    frozenset({'minimalist', 'glam'}),      # 0.729 — understated ≠ sparkly/maximal
    frozenset({'minimalist', 'colorful'}),  # 0.684 — understated ≠ bold color
    frozenset({'minimalist', 'bohemian'}),  # 0.711 — clean ≠ eclectic
    frozenset({'minimalist', 'bold'}),      # restrained ≠ bold

    # --- Bohemian vs. structured ---
    frozenset({'bohemian', 'polished'}),    # free-flowing ≠ tailored

    # --- Retro vs. modern ---
    frozenset({'retro', 'urban'}),          # throwback ≠ modern city

    # --- Playful vs. serious ---
    frozenset({'playful', 'polished'}),     # quirky ≠ put-together
    frozenset({'fun', 'sophisticated'}),    # carefree ≠ refined

    # --- Breadth fix 4: new vibe incompatibilities ---
    frozenset({'sexy', 'modest'}),          # opposites
    frozenset({'sexy', 'cozy'}),            # allure ≠ comfort
    frozenset({'sexy', 'sporty'}),          # allure ≠ athletic
    frozenset({'sultry', 'sporty'}),        # allure ≠ athletic
    frozenset({'sultry', 'cozy'}),          # allure ≠ comfort
    frozenset({'professional', 'loungy'}),  # work ≠ loungewear
    frozenset({'professional', 'sporty'}),  # work ≠ athletic
    frozenset({'modest', 'bold'}),          # covered ≠ statement
}

# Non-canonical vibes that GPT assigns but carry no discriminative signal.
# These match nearly everything at 0.85+ (e.g., "versatile"↔"casual" 0.888,
# "practical"↔"dressy" 0.863). Stripped from item_vibes before matching.
_VIBE_TOO_GENERIC = {'versatile', 'practical', 'simple', 'modern', 'clean'}


def _get_vibe_embeddings() -> dict | None:
    """Lazily compute and cache FashionCLIP text embeddings for canonical vibes."""
    global _VIBE_EMBEDDINGS
    if _VIBE_EMBEDDINGS is not None:
        return _VIBE_EMBEDDINGS
    with _VIBE_LOCK:
        if _VIBE_EMBEDDINGS is not None:
            return _VIBE_EMBEDDINGS
        try:
            model, processor = load_fashionclip_model()
            embeddings = {}
            for vibe in _CANONICAL_VIBES:
                emb = generate_text_embedding(f"{vibe} fashion style", model, processor)
                embeddings[vibe] = emb / (np.linalg.norm(emb) + 1e-9)
            _VIBE_EMBEDDINGS = embeddings
            logger.info(f"[VIBE_EMBEDDINGS] Loaded {len(embeddings)} canonical vibe embeddings")
            return _VIBE_EMBEDDINGS
        except Exception as e:
            logger.warning(f"[VIBE_EMBEDDINGS] Failed to load: {e}, falling back to synonym matching")
            return None


def vibe_embedding_similarity(vibe1: str, vibe2: str) -> float:
    """Return 0-1 cosine similarity between two vibe terms using FashionCLIP embeddings.

    Falls back to 0.0 if embeddings are unavailable.
    Known-incompatible pairs (from _VIBE_INCOMPATIBLE) return 0.0 immediately.
    """
    v1 = vibe1.lower().strip()
    v2 = vibe2.lower().strip()
    if v1 == v2:
        return 1.0

    # Check override map before computing embedding similarity
    if frozenset({v1, v2}) in _VIBE_INCOMPATIBLE:
        return 0.0

    embeddings = _get_vibe_embeddings()
    if embeddings is None:
        return 0.0

    emb1 = embeddings.get(v1)
    if emb1 is None:
        emb1 = _VIBE_EXTRAS.get(v1)
    emb2 = embeddings.get(v2)
    if emb2 is None:
        emb2 = _VIBE_EXTRAS.get(v2)

    # If either vibe isn't in canonical set, generate on the fly (capped)
    if emb1 is None or emb2 is None:
        try:
            model, processor = load_fashionclip_model()
            # Generate embeddings outside lock (slow ML inference)
            if emb1 is None:
                e = generate_text_embedding(f"{v1} fashion style", model, processor)
                emb1 = e / (np.linalg.norm(e) + 1e-9)
            if emb2 is None:
                e = generate_text_embedding(f"{v2} fashion style", model, processor)
                emb2 = e / (np.linalg.norm(e) + 1e-9)
            # Only hold lock for dict mutation
            with _VIBE_LOCK:
                if v1 not in _VIBE_EXTRAS and len(_VIBE_EXTRAS) < _VIBE_EXTRAS_MAX:
                    _VIBE_EXTRAS[v1] = emb1
                if v2 not in _VIBE_EXTRAS and len(_VIBE_EXTRAS) < _VIBE_EXTRAS_MAX:
                    _VIBE_EXTRAS[v2] = emb2
        except Exception:
            return 0.0

    sim = float(np.dot(emb1, emb2))
    return max(0.0, sim)  # Clamp negative similarities


# =============================================================================
# 2.21: Pre-warm CLIP vibe embeddings on import
# =============================================================================

def precompute_vibe_embeddings():
    """
    Pre-warm CLIP vibe embeddings at module load time.
    Called at bottom of module to eliminate first-request latency.
    Thread-safe: uses same lock as _get_vibe_embeddings().
    """
    try:
        result = _get_vibe_embeddings()
        if result is not None:
            logger.info(f"[VIBE_PREWARM] Pre-computed {len(result)} vibe embeddings at module load")
        else:
            logger.warning("[VIBE_PREWARM] Failed to pre-compute vibe embeddings (model not available)")
    except Exception as e:
        logger.warning(f"[VIBE_PREWARM] Pre-warm failed (non-fatal): {e}")


# Non-blocking: daemon thread runs concurrently with server startup
_threading.Thread(target=precompute_vibe_embeddings, daemon=True, name="vibe-prewarm").start()
