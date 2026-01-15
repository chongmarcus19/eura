"""
Computer Vision Services for Mira
Provides clothing segmentation, person detection, and embedding generation
"""

# Clothing segmentation (SegFormer B2)
from .clothing_segmentor import ClothingSegmentor

# Alternative segmentation (CLIPSeg)
from .clipseg_segmentor import CLIPSegClothingSegmentor

# Person detection (Detectron2) - Optional, requires detectron2
try:
    from .person_detector import PersonSegmentor
except ImportError:
    PersonSegmentor = None  # detectron2 not installed

# FashionCLIP embeddings
from .fashion_clip import (
    load_fashionclip_model,
    generate_image_embedding,
    generate_text_embedding,
    load_and_preprocess_image
)

# Async FashionCLIP for Pinterest integration
from .fashion_clip_async import (
    AsyncFashionCLIP,
    get_async_fashionclip
)

# Color analysis
from .color_analysis import (
    get_color_tone,
    tones_compatible,
    get_color_analysis
)

__all__ = [
    # Segmentation
    'ClothingSegmentor',
    'CLIPSegClothingSegmentor',
    'PersonSegmentor',
    
    # Embeddings
    'load_fashionclip_model',
    'generate_image_embedding',
    'generate_text_embedding',
    'load_and_preprocess_image',
    
    # Async FashionCLIP
    'AsyncFashionCLIP',
    'get_async_fashionclip',
    
    # Color Analysis
    'get_color_tone',
    'tones_compatible',
    'get_color_analysis',
]
