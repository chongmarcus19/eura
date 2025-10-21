#!/usr/bin/env python3
"""
Text Embedding Generator using FashionCLIP
==========================================
Converts text descriptions to FashionCLIP text embeddings.
Works with semantic descriptions from OpenAI analysis.
"""

import torch
import numpy as np
from pathlib import Path
from transformers import CLIPProcessor, CLIPModel

def load_fashionclip_model():
    """Load FashionCLIP model and processor"""
    try:
        model_name = "patrickjohncyh/fashion-clip"
        model = CLIPModel.from_pretrained(model_name)
        processor = CLIPProcessor.from_pretrained(model_name)
        return model, processor
    except Exception as e:
        raise Exception(f"Failed to load FashionCLIP model: {e}")

def generate_text_embedding(text, model=None, processor=None):
    """
    Generate text embedding using FashionCLIP
    
    Args:
        text: Text description
        model: CLIP model (optional, will load if not provided)
        processor: CLIP processor (optional, will load if not provided)
    
    Returns:
        numpy.ndarray: Text embedding vector (512-dimensional)
    """
    
    # Load model if not provided
    if model is None or processor is None:
        model, processor = load_fashionclip_model()
    
    # Generate text embedding
    with torch.no_grad():
        text_inputs = processor(text=[text], return_tensors="pt", padding=True)
        text_features = model.get_text_features(**text_inputs)
        # Normalize the features
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)
    
    # Convert to numpy
    embedding = text_features.squeeze().numpy()
    return embedding

def generate_text_embeddings_from_semantics(semantic_analysis_result, model=None, processor=None):
    """
    Generate text embedding from OpenAI semantic analysis result
    
    Args:
        semantic_analysis_result: Result dict from openai_semantic_analysis
        model: CLIP model (optional)
        processor: CLIP processor (optional)
    
    Returns:
        dict: Results with text embedding
    """
    
    if not semantic_analysis_result['success']:
        return {
            'success': False,
            'error': 'Semantic analysis failed',
            'image_path': semantic_analysis_result.get('image_path')
        }
    
    try:
        # Get the natural language description
        description = semantic_analysis_result['description']
        
        # Generate embedding
        embedding = generate_text_embedding(description, model, processor)
        
        return {
            'success': True,
            'image_path': semantic_analysis_result['image_path'],
            'text_description': description,
            'text_embedding': embedding,
            'semantics': semantic_analysis_result['semantics']
        }
        
    except Exception as e:
        return {
            'success': False,
            'error': str(e),
            'image_path': semantic_analysis_result.get('image_path')
        }

def save_text_embedding(embedding, output_path):
    """Save text embedding to file"""
    np.save(output_path, embedding)

def process_clothing_item_text_embeddings(image_path, semantic_analysis_result, save_path=None):
    """
    Complete pipeline: semantic analysis result -> text embedding -> save
    
    Args:
        image_path: Path to clothing item image
        semantic_analysis_result: Result from OpenAI analysis
        save_path: Optional path to save embedding
    
    Returns:
        dict: Results with text embedding
    """
    
    print(f"📝 Generating text embedding for: {Path(image_path).name}")
    
    # Load FashionCLIP once
    model, processor = load_fashionclip_model()
    
    # Generate text embedding
    result = generate_text_embeddings_from_semantics(semantic_analysis_result, model, processor)
    
    if result['success']:
        print(f"   ✅ Text embedding generated (512-dim)")
        print(f"   💬 Description: {result['text_description'][:100]}...")
        
        # Save if path provided
        if save_path:
            save_text_embedding(result['text_embedding'], save_path)
            print(f"   💾 Saved to: {save_path}")
    else:
        print(f"   ❌ Failed: {result['error']}")
    
    return result

def main():
    """Test function"""
    import sys
    from openai_semantic_analysis import analyze_clothing_with_openai
    
    if len(sys.argv) > 1:
        image_path = sys.argv[1]
    else:
        print("Usage: python text_embedding_generator.py <image_path>")
        sys.exit(1)
    
    print("🧠 Text Embedding Generator")
    print("=" * 60)
    
    # First get semantic analysis
    print("\n1️⃣ Running OpenAI semantic analysis...")
    semantic_result = analyze_clothing_with_openai(image_path)
    
    if not semantic_result['success']:
        print(f"❌ Semantic analysis failed: {semantic_result['error']}")
        sys.exit(1)
    
    print(f"   ✅ Description: {semantic_result['description']}")
    
    # Generate text embedding
    print("\n2️⃣ Generating text embedding...")
    result = process_clothing_item_text_embeddings(image_path, semantic_result)
    
    if result['success']:
        print(f"\n✅ Text embedding generated successfully!")
        print(f"   Shape: {result['text_embedding'].shape}")
        print(f"   Norm: {np.linalg.norm(result['text_embedding']):.4f}")
    else:
        print(f"\n❌ Failed: {result['error']}")

if __name__ == "__main__":
    main()
