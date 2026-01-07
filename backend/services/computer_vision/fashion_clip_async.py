#!/usr/bin/env python3
"""
Async Marqo-FashionCLIP Wrapper for Pinterest Style DNA.

Provides async interface to Marqo-FashionCLIP for:
1. Processing images from bytes (not just file paths)
2. Running sync operations in thread pool
3. Text-image similarity for fashion content verification

Uses OpenCLIP for superior fashion-domain embeddings.
Used by Pinterest sync service to extract style preferences.
"""

import asyncio
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, List, Tuple

import numpy as np
import torch
from PIL import Image, ImageEnhance
import open_clip

from .fashion_clip import load_fashionclip_model, FASHIONCLIP_MODEL_NAME

logger = logging.getLogger(__name__)

# Module-level cache for preprocessor
_preprocess_val = None


class AsyncFashionCLIP:
    """
    Async wrapper for Marqo-FashionCLIP model operations.
    
    Usage:
        fashionclip = AsyncFashionCLIP()
        await fashionclip.initialize()
        
        # From image bytes
        embedding = await fashionclip.get_image_embedding(image_bytes)
        
        # Check if fashion content
        similarity = await fashionclip.text_image_similarity("clothing outfit", embedding)
    """
    
    def __init__(self, max_workers: int = 2):
        """
        Initialize async Marqo-FashionCLIP wrapper.
        
        Args:
            max_workers: Max threads for running model inference
        """
        self.model = None
        self.tokenizer = None
        self.preprocess_val = None
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._initialized = False
        self._lock = asyncio.Lock()
    
    async def initialize(self) -> bool:
        """
        Load Marqo-FashionCLIP model (thread-safe, loads once).
        
        Returns:
            True if initialized successfully
        """
        global _preprocess_val
        async with self._lock:
            if self._initialized:
                return True
            
            try:
                logger.info("Loading Marqo-FashionCLIP model for Pinterest style extraction...")
                
                # Run model loading in thread pool (it's CPU/IO intensive)
                loop = asyncio.get_event_loop()
                
                def _load_model():
                    model, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(FASHIONCLIP_MODEL_NAME)
                    tokenizer = open_clip.get_tokenizer(FASHIONCLIP_MODEL_NAME)
                    return model, tokenizer, preprocess_val
                
                self.model, self.tokenizer, self.preprocess_val = await loop.run_in_executor(
                    self._executor,
                    _load_model
                )
                _preprocess_val = self.preprocess_val
                
                self._initialized = True
                logger.info("✓ Marqo-FashionCLIP model loaded successfully")
                return True
                
            except Exception as e:
                logger.error(f"Failed to load Marqo-FashionCLIP model: {e}")
                return False
    
    def _preprocess_image_bytes(self, image_bytes: bytes) -> Image.Image:
        """
        Preprocess image from bytes for Marqo-FashionCLIP.
        
        Args:
            image_bytes: Raw image bytes
            
        Returns:
            Preprocessed PIL Image
        """
        # Load image from bytes
        image = Image.open(io.BytesIO(image_bytes)).convert('RGB')
        
        # Resize to optimal size for CLIP (preserving aspect ratio)
        max_size = 512
        if max(image.size) > max_size:
            image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        
        # Enhance for better feature recognition
        enhancer = ImageEnhance.Contrast(image)
        image = enhancer.enhance(1.2)
        
        enhancer = ImageEnhance.Sharpness(image)
        image = enhancer.enhance(1.1)
        
        return image
    
    def _generate_embedding_sync(self, image: Image.Image) -> np.ndarray:
        """
        Generate embedding synchronously (runs in thread pool).
        
        Args:
            image: PIL Image
            
        Returns:
            512-dim numpy array
        """
        with torch.no_grad():
            # Use OpenCLIP preprocessing
            image_tensor = self.preprocess_val(image).unsqueeze(0)
            # Generate normalized embedding
            image_features = self.model.encode_image(image_tensor, normalize=True)
        
        return image_features.squeeze().numpy()
    
    def _text_image_similarity_sync(
        self, 
        text: str, 
        image_embedding: np.ndarray
    ) -> float:
        """
        Calculate text-image similarity synchronously.
        
        Args:
            text: Text query
            image_embedding: Pre-computed image embedding
            
        Returns:
            Similarity score (0-1)
        """
        with torch.no_grad():
            # Tokenize and get text embedding using OpenCLIP
            text_tokens = self.tokenizer([text])
            text_features = self.model.encode_text(text_tokens, normalize=True)
            
            # Convert image embedding to tensor
            image_tensor = torch.from_numpy(image_embedding).unsqueeze(0)
            
            # Cosine similarity (already normalized)
            similarity = (image_tensor @ text_features.T).squeeze()
            
            return float(similarity.item())
    
    async def get_image_embedding(self, image_bytes: bytes) -> Optional[np.ndarray]:
        """
        Get FashionCLIP embedding for image bytes.
        
        Args:
            image_bytes: Raw image data (PNG, JPEG, etc.)
            
        Returns:
            512-dim numpy array or None if failed
        """
        if not self._initialized:
            await self.initialize()
        
        if not self._initialized:
            logger.error("FashionCLIP not initialized")
            return None
        
        try:
            loop = asyncio.get_event_loop()
            
            # Preprocess (PIL operations)
            image = await loop.run_in_executor(
                self._executor,
                self._preprocess_image_bytes,
                image_bytes
            )
            
            # Generate embedding (model inference)
            embedding = await loop.run_in_executor(
                self._executor,
                self._generate_embedding_sync,
                image
            )
            
            return embedding
            
        except Exception as e:
            logger.warning(f"Failed to generate embedding: {e}")
            return None
    
    async def text_image_similarity(
        self, 
        text: str, 
        image_embedding: np.ndarray
    ) -> float:
        """
        Calculate similarity between text query and image embedding.
        
        Args:
            text: Text description (e.g., "clothing outfit")
            image_embedding: Pre-computed 512-dim embedding
            
        Returns:
            Similarity score (typically 0.2-0.4 for CLIP)
        """
        if not self._initialized:
            await self.initialize()
        
        if not self._initialized:
            return 0.0
        
        try:
            loop = asyncio.get_event_loop()
            similarity = await loop.run_in_executor(
                self._executor,
                self._text_image_similarity_sync,
                text,
                image_embedding
            )
            return similarity
            
        except Exception as e:
            logger.warning(f"Failed to calculate similarity: {e}")
            return 0.0
    
    async def get_batch_embeddings(
        self, 
        images_bytes: List[bytes]
    ) -> List[Optional[np.ndarray]]:
        """
        Get embeddings for multiple images.
        
        Args:
            images_bytes: List of image byte data
            
        Returns:
            List of embeddings (None for failed images)
        """
        # Process concurrently (limited by executor pool)
        tasks = [self.get_image_embedding(img_bytes) for img_bytes in images_bytes]
        return await asyncio.gather(*tasks)
    
    async def verify_fashion_content(
        self,
        embedding: np.ndarray,
        threshold: float = 0.25
    ) -> Tuple[bool, float]:
        """
        Verify if an image embedding represents fashion content.
        
        Uses text-image similarity with fashion-related queries.
        
        Args:
            embedding: 512-dim image embedding
            threshold: Minimum similarity to be considered fashion
            
        Returns:
            Tuple of (is_fashion, confidence)
        """
        # Fashion-related text queries
        fashion_queries = [
            "clothing outfit",
            "fashion clothes", 
            "shirt pants dress",
            "person wearing outfit",
        ]
        
        # Non-fashion queries for comparison
        non_fashion_queries = [
            "food plate meal",
            "landscape scenery nature",
            "building architecture",
        ]
        
        # Calculate fashion similarities
        fashion_scores = []
        for query in fashion_queries:
            score = await self.text_image_similarity(query, embedding)
            fashion_scores.append(score)
        
        max_fashion = max(fashion_scores)
        avg_fashion = sum(fashion_scores) / len(fashion_scores)
        
        # Calculate non-fashion similarities
        non_fashion_scores = []
        for query in non_fashion_queries:
            score = await self.text_image_similarity(query, embedding)
            non_fashion_scores.append(score)
        
        max_non_fashion = max(non_fashion_scores)
        
        # Decision: fashion score should be higher than non-fashion
        # and above absolute threshold
        is_fashion = (max_fashion > max_non_fashion * 1.1) and (max_fashion >= threshold)
        confidence = max_fashion
        
        logger.debug(
            f"Fashion verification: is_fashion={is_fashion}, "
            f"fashion_max={max_fashion:.3f}, non_fashion_max={max_non_fashion:.3f}"
        )
        
        return is_fashion, confidence
    
    def close(self):
        """Clean up resources."""
        self._executor.shutdown(wait=False)
    
    async def __aenter__(self):
        await self.initialize()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self.close()


# Singleton instance for reuse
_async_fashionclip: Optional[AsyncFashionCLIP] = None


async def get_async_fashionclip() -> AsyncFashionCLIP:
    """
    Get or create singleton AsyncFashionCLIP instance.
    
    Usage:
        fashionclip = await get_async_fashionclip()
        embedding = await fashionclip.get_image_embedding(image_bytes)
    """
    global _async_fashionclip
    
    if _async_fashionclip is None:
        _async_fashionclip = AsyncFashionCLIP()
        await _async_fashionclip.initialize()
    
    return _async_fashionclip
