#!/usr/bin/env python3
"""
Marqo-FashionCLIP Image Analysis
Loads Marqo-FashionCLIP model from Hugging Face and analyzes clothing images.

Marqo-FashionCLIP is fine-tuned specifically for fashion domains and outperforms
earlier FashionCLIP variants on standard fashion datasets for search/retrieval
and semantic tasks (colors, materials, categories, textual descriptions, etc.).

Uses OpenCLIP for model loading as recommended by Marqo.
"""

from pathlib import Path

import numpy as np
import open_clip
import torch
from PIL import Image

# Marqo-FashionCLIP - superior fashion-domain embeddings
# https://huggingface.co/Marqo/marqo-fashionCLIP
FASHIONCLIP_MODEL_NAME = "hf-hub:Marqo/marqo-fashionCLIP"

# Module-level cache for preprocessor (set during model load)
_preprocess_val = None

# Lazy-loaded singleton model/tokenizer for convenience wrappers
# NOTE: duplicate singleton also exists in methods/generation.py
#       — consolidate to a single location in future cleanup
import threading

_singleton_model = None
_singleton_tokenizer = None
_singleton_lock = threading.Lock()


def _get_model_and_tokenizer():
    """Lazy-load and cache the FashionCLIP model singleton. Thread-safe."""
    global _singleton_model, _singleton_tokenizer
    if _singleton_model is not None:
        return _singleton_model, _singleton_tokenizer  # Fast path — no lock
    with _singleton_lock:
        if _singleton_model is None:  # Double-checked locking
            _singleton_model, _singleton_tokenizer = _load_fashionclip_model_fresh()
    return _singleton_model, _singleton_tokenizer


def _load_fashionclip_model_fresh():
    """Internal: create a fresh model instance. Use load_fashionclip_model() instead."""
    global _preprocess_val
    try:
        model, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(FASHIONCLIP_MODEL_NAME)
        tokenizer = open_clip.get_tokenizer(FASHIONCLIP_MODEL_NAME)
        _preprocess_val = preprocess_val
        return model, tokenizer
    except Exception as e:
        raise Exception(f"Failed to load Marqo-FashionCLIP model: {e}")


def load_fashionclip_model():
    """
    Load Marqo-FashionCLIP model and tokenizer, using the singleton cache.

    All callers get the same cached model instance. The model is loaded once
    on first call and reused for all subsequent calls (thread-safe).

    Returns:
        model: OpenCLIP model (Marqo-FashionCLIP)
        processor: Tuple of (tokenizer, preprocess_val) for compatibility
    """
    return _get_model_and_tokenizer()


def load_and_preprocess_image(image_path: str):
    """
    Load and preprocess image for FashionCLIP

    Args:
        image_path: Path to the image file

    Returns:
        image: PIL Image object
    """
    try:
        image = Image.open(image_path).convert("RGB")

        # Enhance image quality for better recognition
        from PIL import ImageEnhance

        # Resize to optimal size for CLIP
        max_size = 512
        if max(image.size) > max_size:
            image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)

        # Enhance contrast and sharpness for better feature recognition
        enhancer = ImageEnhance.Contrast(image)
        image = enhancer.enhance(1.2)

        enhancer = ImageEnhance.Sharpness(image)
        image = enhancer.enhance(1.1)

        return image

    except Exception as e:
        raise Exception(f"Failed to load image {image_path}: {e}")


def generate_image_embedding(model_or_image, processor=None, image=None):
    """
    Generate image embedding using Marqo-FashionCLIP.

    Supports two calling conventions:
      1. generate_image_embedding(model, processor, image)  — explicit model
      2. generate_image_embedding(image_data)               — lazy-loads singleton model
         where image_data is PIL Image or raw bytes

    Returns:
        embedding: Numpy array of image features (512-dimensional)
    """
    global _preprocess_val

    # Detect calling convention
    if processor is not None and image is not None:
        # Convention 1: (model, processor, image)
        model = model_or_image
        pil_image = image
    else:
        # Convention 2: (image_data) — lazy-load model
        model, _ = _get_model_and_tokenizer()
        pil_image = model_or_image

    # Convert bytes to PIL Image if needed
    if isinstance(pil_image, (bytes, memoryview, bytearray)):
        import io

        pil_image = Image.open(io.BytesIO(bytes(pil_image))).convert("RGB")

    # If preprocess_val not cached, reload model to get it
    if _preprocess_val is None:
        _, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(FASHIONCLIP_MODEL_NAME)
        _preprocess_val = preprocess_val

    with torch.no_grad():
        # Preprocess image using OpenCLIP transforms
        image_tensor = _preprocess_val(pil_image).unsqueeze(0)
        # Generate normalized embedding
        image_features = model.encode_image(image_tensor, normalize=True)

    # Convert to numpy for easier handling
    embedding = image_features.squeeze().numpy()
    return embedding


def generate_text_embedding(text_or_model, model=None, processor=None):
    """
    Generate text embedding using Marqo-FashionCLIP.

    Supports two calling conventions:
      1. generate_text_embedding(text, model, processor)  — explicit model
      2. generate_text_embedding(text)                    — lazy-loads singleton model

    Returns:
        embedding: Numpy array of text features (512-dimensional)
    """
    # Detect calling convention
    if model is not None and processor is not None:
        # Convention 1: (text, model, processor)
        text = text_or_model
        tokenizer = processor
    elif isinstance(text_or_model, str):
        # Convention 2: (text) — lazy-load model
        text = text_or_model
        model, tokenizer = _get_model_and_tokenizer()
    else:
        raise TypeError(f"Expected str for text, got {type(text_or_model)}")

    with torch.no_grad():
        # Tokenize text using OpenCLIP tokenizer
        text_tokens = tokenizer([text])
        # Generate normalized embedding
        text_features = model.encode_text(text_tokens, normalize=True)

    # Convert to numpy
    embedding = text_features.squeeze().numpy()
    return embedding


def predict_category(model, processor, image, categories=None):
    """
    Predict category for the image using text-image similarity

    Args:
        model: Marqo-FashionCLIP OpenCLIP model
        processor: OpenCLIP tokenizer
        image: PIL Image
        categories: List of category names to compare against

    Returns:
        dict: Prediction results with category, confidence, and all scores
    """
    global _preprocess_val
    print("🏷️  Predicting category...")

    # If preprocess_val not cached, reload model to get it
    if _preprocess_val is None:
        _, preprocess_train, preprocess_val = open_clip.create_model_and_transforms(FASHIONCLIP_MODEL_NAME)
        _preprocess_val = preprocess_val

    # Default fashion categories if none provided
    if categories is None:
        categories = [
            # Upper body - more specific
            "flannel shirt",
            "long sleeve shirt",
            "short sleeve shirt",
            "t-shirt",
            "button up shirt",
            "dress shirt",
            "polo shirt",
            "tank top",
            "blouse",
            "sweater",
            "pullover",
            "cardigan",
            "hoodie",
            "sweatshirt",
            "jacket",
            "blazer",
            "coat",
            "vest",
            "denim jacket",
            # Lower body - more specific
            "jeans",
            "denim pants",
            "chinos",
            "dress pants",
            "cargo pants",
            "sweatpants",
            "joggers",
            "leggings",
            "yoga pants",
            "shorts",
            "bermuda shorts",
            "skirt",
            "mini skirt",
            "midi skirt",
            "maxi skirt",
            "dress",
            "sundress",
            "maxi dress",
            "mini dress",
            # Accessories
            "shoes",
            "sneakers",
            "running shoes",
            "dress shoes",
            "boots",
            "ankle boots",
            "knee high boots",
            "sandals",
            "flip flops",
            "heels",
            "hat",
            "baseball cap",
            "beanie",
            "scarf",
            "belt",
            "tie",
            "bow tie",
        ]

    # Try different text prompt formats for better results
    text_formats = [
        categories,  # Simple category names
        [f"a {category}" for category in categories],  # "a flannel shirt"
        [f"a person wearing a {category}" for category in categories],  # "a person wearing a flannel shirt"
        [f"fashion clothing {category}" for category in categories],  # "fashion clothing flannel shirt"
        [f"{category} apparel" for category in categories],  # "flannel shirt apparel"
    ]

    best_confidence = 0
    best_results = None

    # Preprocess image once (using OpenCLIP transforms)
    image_tensor = _preprocess_val(image).unsqueeze(0)

    for format_idx, text_inputs in enumerate(text_formats):
        # Get similarity scores using OpenCLIP API
        with torch.no_grad():
            # Get image features
            image_features = model.encode_image(image_tensor, normalize=True)

            # Tokenize and get text features
            text_tokens = processor(text_inputs)
            text_features = model.encode_text(text_tokens, normalize=True)

            # Calculate similarity scores (features are already normalized)
            similarity = (image_features @ text_features.T).squeeze()

            # Try different temperature values
            for temp in [1.0, 10.0, 50.0, 100.0]:
                logits = similarity * temp
                probs = torch.softmax(logits, dim=0)
                max_prob = probs.max().item()

                if max_prob > best_confidence:
                    best_confidence = max_prob
                    scores = probs.numpy()
                    predicted_idx = np.argmax(scores)
                    best_results = {
                        "categories": categories,
                        "scores": scores,
                        "predicted_idx": predicted_idx,
                        "temperature": temp,
                        "format": format_idx + 1,
                        "text_format": text_inputs[0],
                    }

    # Use best results
    if best_results:
        scores = best_results["scores"]
        predicted_idx = best_results["predicted_idx"]
        categories = best_results["categories"]
    else:
        # Fallback to simple approach
        with torch.no_grad():
            image_features = model.encode_image(image_tensor, normalize=True)
            text_tokens = processor(categories)
            text_features = model.encode_text(text_tokens, normalize=True)

            similarity = (image_features @ text_features.T).squeeze()
            logits = similarity * 10.0
            probs = torch.softmax(logits, dim=0)
            scores = probs.numpy()
            predicted_idx = np.argmax(scores)

    predicted_category = categories[predicted_idx]
    confidence = scores[predicted_idx]

    # Create results dictionary
    results = {
        "predicted_category": predicted_category,
        "confidence": float(confidence),
        "all_scores": {cat: float(score) for cat, score in zip(categories, scores)},
    }

    return results


def get_embedding_summary(embedding):
    """
    Get summary statistics of the embedding vector

    Args:
        embedding: Numpy array embedding vector

    Returns:
        dict: Summary statistics
    """
    return {
        "shape": embedding.shape,
        "dtype": str(embedding.dtype),
        "min_value": float(embedding.min()),
        "max_value": float(embedding.max()),
        "mean": float(embedding.mean()),
        "std": float(embedding.std()),
        "norm": float(np.linalg.norm(embedding)),
    }


def get_top_categories(results, top_k=5):
    """
    Get top K category predictions

    Args:
        results: Dictionary with prediction results
        top_k: Number of top categories to return

    Returns:
        list: Top K categories with scores
    """
    sorted_scores = sorted(results["all_scores"].items(), key=lambda x: x[1], reverse=True)
    return [(category, float(score)) for category, score in sorted_scores[:top_k]]


def analyze_clothing_item(image_path, save_embedding=False):
    """
    Analyze a clothing item image with FashionCLIP

    Args:
        image_path: Path to the clothing item image
        save_embedding: Whether to save the embedding to file

    Returns:
        dict: Analysis results with embedding, category prediction, and summary
    """
    try:
        # Load FashionCLIP model
        model, processor = load_fashionclip_model()

        # Load and preprocess image
        image = load_and_preprocess_image(image_path)

        # Generate image embedding
        embedding = generate_image_embedding(model, processor, image)

        # Predict category
        category_results = predict_category(model, processor, image)

        # Get summary statistics
        embedding_summary = get_embedding_summary(embedding)
        top_categories = get_top_categories(category_results)

        # Save embedding if requested
        embedding_path = None
        if save_embedding:
            embedding_path = Path(image_path).parent / "fashionclip_embedding.npy"
            np.save(embedding_path, embedding)

        return {
            "success": True,
            "image_path": image_path,
            "predicted_category": category_results["predicted_category"],
            "confidence": category_results["confidence"],
            "top_categories": top_categories,
            "embedding": embedding,  # Return as numpy array, not list
            "embedding_summary": embedding_summary,
            "embedding_path": str(embedding_path) if embedding_path else None,
        }

    except Exception as e:
        return {"success": False, "error": str(e), "image_path": image_path}


def main():
    """
    Main function for command line usage
    """
    import sys

    if len(sys.argv) > 1:
        image_path = sys.argv[1]
    else:
        # Default test path
        backend_dir = Path(__file__).resolve().parent.parent
        image_path = str(
            backend_dir / "clothing_segmentation_results" / "individual_items" / "clothing_item_04_top.jpg"
        )

    print("🌟 FashionCLIP Image Analysis")
    print("=" * 60)
    print(f"📷 Analyzing: {image_path}")

    results = analyze_clothing_item(image_path, save_embedding=True)

    if results["success"]:
        print("\n🏷️  Results:")
        print(f"   Predicted: {results['predicted_category']}")
        print(f"   Confidence: {results['confidence']:.4f}")
        print("\n📊 Top 5 Categories:")
        for i, (category, score) in enumerate(results["top_categories"]):
            print(f"   {i + 1}. {category}: {score:.4f}")

        if results["embedding_path"]:
            print(f"\n💾 Embedding saved to: {results['embedding_path']}")

        print("\n🎉 Analysis completed successfully!")
    else:
        print(f"\n❌ Analysis failed: {results['error']}")

    return results


if __name__ == "__main__":
    results = main()
