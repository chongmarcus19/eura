"""
Computer Vision Services for Mira
Provides clothing segmentation, person detection, and embedding generation
"""

# Clothing segmentation (SegFormer B2 - Legacy)
# Alternative segmentation (CLIPSeg)
from .clipseg_segmentor import CLIPSegClothingSegmentor
from .clothing_segmentor import ClothingSegmentor as LegacyClothingSegmentor

# New FASHN segmentation system
from .clothing_segmentor_fashn import (
    BaseSegmentor,
    ExtractedItem,
    FashnSegmentor,
    SegFormerB2Segmentor,
    score_item_quality,
    segment_with_fallback,
)

# Person detection (Detectron2) - optional, requires special installation
try:
    from .person_detector import PersonSegmentor
except ImportError:
    PersonSegmentor = None

# FashionCLIP embeddings
# Color analysis
from .color_analysis import get_color_analysis, get_color_tone, tones_compatible
from .fashion_clip import (
    generate_image_embedding,
    generate_text_embedding,
    load_and_preprocess_image,
    load_fashionclip_model,
)

# Async FashionCLIP for Pinterest integration
from .fashion_clip_async import AsyncFashionCLIP, get_async_fashionclip

__all__ = [
    # Segmentation
    "ClothingSegmentor",
    "CLIPSegClothingSegmentor",
    "PersonSegmentor",
    # Embeddings
    "load_fashionclip_model",
    "generate_image_embedding",
    "generate_text_embedding",
    "load_and_preprocess_image",
    # Async FashionCLIP
    "AsyncFashionCLIP",
    "get_async_fashionclip",
    # Color Analysis
    "get_color_tone",
    "tones_compatible",
    "get_color_analysis",
]
