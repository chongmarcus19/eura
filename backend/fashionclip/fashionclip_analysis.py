#!/usr/bin/env python3
"""
FashionCLIP Image Analysis
Loads FashionCLIP model from Hugging Face and analyzes clothing images
"""

import torch
from transformers import CLIPProcessor, CLIPModel
from PIL import Image
import numpy as np
from pathlib import Path

def load_fashionclip_model():
    """
    Load FashionCLIP model and processor from Hugging Face
    
    Returns:
        model: CLIP model
        processor: CLIP processor
    """
    try:
        model_name = "patrickjohncyh/fashion-clip"
        model = CLIPModel.from_pretrained(model_name)
        processor = CLIPProcessor.from_pretrained(model_name)
        return model, processor
        
    except Exception as e:
        raise Exception(f"Failed to load FashionCLIP model: {e}")

def load_and_preprocess_image(image_path: str):
    """
    Load and preprocess image for FashionCLIP
    
    Args:
        image_path: Path to the image file
        
    Returns:
        image: PIL Image object
    """
    try:
        image = Image.open(image_path).convert('RGB')
        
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

def generate_image_embedding(model, processor, image):
    """
    Generate image embedding using FashionCLIP
    
    Args:
        model: CLIP model
        processor: CLIP processor
        image: PIL Image
        
    Returns:
        embedding: Numpy array of image features
    """
    with torch.no_grad():
        inputs = processor(images=image, return_tensors="pt")
        image_features = model.get_image_features(**inputs)
        # Normalize the features
        image_features = image_features / image_features.norm(dim=-1, keepdim=True)
    
    # Convert to numpy for easier handling
    embedding = image_features.squeeze().numpy()
    return embedding

def predict_category(model, processor, image, categories=None):
    """
    Predict category for the image using text-image similarity
    
    Args:
        model: CLIP model
        processor: CLIP processor
        image: PIL Image
        categories: List of category names to compare against
        
    Returns:
        predicted_category: Most likely category
        scores: Similarity scores for all categories
    """
    print("🏷️  Predicting category...")
    
    # Default fashion categories if none provided
    if categories is None:
        categories = [
            # Upper body - more specific
            "flannel shirt", "long sleeve shirt", "short sleeve shirt", "t-shirt", 
            "button up shirt", "dress shirt", "polo shirt", "tank top",
            "blouse", "sweater", "pullover", "cardigan", "hoodie", "sweatshirt",
            "jacket", "blazer", "coat", "vest", "denim jacket",
            
            # Lower body - more specific  
            "jeans", "denim pants", "chinos", "dress pants", "cargo pants",
            "sweatpants", "joggers", "leggings", "yoga pants", "shorts",
            "bermuda shorts", "skirt", "mini skirt", "midi skirt", "maxi skirt",
            "dress", "sundress", "maxi dress", "mini dress",
            
            # Accessories
            "shoes", "sneakers", "running shoes", "dress shoes", "boots",
            "ankle boots", "knee high boots", "sandals", "flip flops", "heels",
            "hat", "baseball cap", "beanie", "scarf", "belt", "tie", "bow tie"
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
    
    for format_idx, text_inputs in enumerate(text_formats):
        # Get similarity scores using separate feature extraction
        with torch.no_grad():
            # Get image features
            image_inputs = processor(images=image, return_tensors="pt")
            image_features = model.get_image_features(**image_inputs)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True)
            
            # Get text features
            text_inputs_only = processor(text=text_inputs, return_tensors="pt", padding=True)
            text_features = model.get_text_features(**text_inputs_only)
            text_features = text_features / text_features.norm(dim=-1, keepdim=True)
            
            # Calculate similarity scores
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
                        'categories': categories,
                        'scores': scores,
                        'predicted_idx': predicted_idx,
                        'temperature': temp,
                        'format': format_idx + 1,
                        'text_format': text_inputs[0]
                    }

    
    # Use best results
    if best_results:
        scores = best_results['scores']
        predicted_idx = best_results['predicted_idx']
        categories = best_results['categories']
    else:
        # Fallback to simple approach
        with torch.no_grad():
            image_inputs = processor(images=image, return_tensors="pt")
            image_features = model.get_image_features(**image_inputs)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True)
            
            text_inputs_only = processor(text=categories, return_tensors="pt", padding=True)
            text_features = model.get_text_features(**text_inputs_only)
            text_features = text_features / text_features.norm(dim=-1, keepdim=True)
            
            similarity = (image_features @ text_features.T).squeeze()
            logits = similarity * 10.0
            probs = torch.softmax(logits, dim=0)
            scores = probs.numpy()
            predicted_idx = np.argmax(scores)
    
    predicted_category = categories[predicted_idx]
    confidence = scores[predicted_idx]
    
    # Create results dictionary
    results = {
        'predicted_category': predicted_category,
        'confidence': float(confidence),
        'all_scores': {cat: float(score) for cat, score in zip(categories, scores)}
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
        'shape': embedding.shape,
        'dtype': str(embedding.dtype),
        'min_value': float(embedding.min()),
        'max_value': float(embedding.max()),
        'mean': float(embedding.mean()),
        'std': float(embedding.std()),
        'norm': float(np.linalg.norm(embedding))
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
    sorted_scores = sorted(results['all_scores'].items(), key=lambda x: x[1], reverse=True)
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
            'success': True,
            'image_path': image_path,
            'predicted_category': category_results['predicted_category'],
            'confidence': category_results['confidence'],
            'top_categories': top_categories,
            'embedding': embedding,  # Return as numpy array, not list
            'embedding_summary': embedding_summary,
            'embedding_path': str(embedding_path) if embedding_path else None
        }
        
    except Exception as e:
        return {
            'success': False,
            'error': str(e),
            'image_path': image_path
        }

def main():
    """
    Main function for command line usage
    """
    import sys
    
    if len(sys.argv) > 1:
        image_path = sys.argv[1]
    else:
        image_path = "/home/ubuntu/clothing_segmentation_results/individual_items/clothing_item_04_upper_clothes.jpg"
    
    print("🌟 FashionCLIP Image Analysis")
    print("=" * 60)
    print(f"📷 Analyzing: {image_path}")
    
    results = analyze_clothing_item(image_path, save_embedding=True)
    
    if results['success']:
        print(f"\n🏷️  Results:")
        print(f"   Predicted: {results['predicted_category']}")
        print(f"   Confidence: {results['confidence']:.4f}")
        print(f"\n📊 Top 5 Categories:")
        for i, (category, score) in enumerate(results['top_categories']):
            print(f"   {i+1}. {category}: {score:.4f}")
        
        if results['embedding_path']:
            print(f"\n💾 Embedding saved to: {results['embedding_path']}")
        
        print(f"\n🎉 Analysis completed successfully!")
    else:
        print(f"\n❌ Analysis failed: {results['error']}")
    
    return results

if __name__ == "__main__":
    results = main()
