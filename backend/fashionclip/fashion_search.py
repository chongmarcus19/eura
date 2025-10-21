#!/usr/bin/env python3
"""
Hybrid Fashion Search with Image + Text Embeddings
===================================================
Searches clothing items using combined image and text embeddings.
Computes hybrid similarity score using:
- Image embedding similarity (FashionCLIP image features)
- Text embedding similarity (FashionCLIP text features from OpenAI semantics)
- Final score = average of both similarities
"""

import numpy as np
import torch
from pathlib import Path
from transformers import CLIPProcessor, CLIPModel
from typing import List, Tuple, Dict
import json

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv('/home/ubuntu/.env')
except ImportError:
    pass

def load_fashionclip_model():
    """Load FashionCLIP model and processor"""
    try:
        model_name = "patrickjohncyh/fashion-clip"
        model = CLIPModel.from_pretrained(model_name)
        processor = CLIPProcessor.from_pretrained(model_name)
        return model, processor
    except Exception as e:
        raise Exception(f"Failed to load FashionCLIP model: {e}")

def generate_query_embedding(query_text, model, processor):
    """Generate embedding for search query"""
    with torch.no_grad():
        text_inputs = processor(text=[query_text], return_tensors="pt", padding=True)
        text_features = model.get_text_features(**text_inputs)
        # Normalize
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)
    return text_features.squeeze().numpy()

def cosine_similarity(vec1, vec2):
    """Compute cosine similarity between two vectors"""
    return np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))

def load_embeddings_from_directory(embeddings_dir):
    """
    Load all embeddings from a directory
    
    Returns:
        dict: {item_name: embedding_array}
    """
    embeddings = {}
    embeddings_path = Path(embeddings_dir)
    
    if not embeddings_path.exists():
        return embeddings
    
    for embedding_file in embeddings_path.glob("*.npy"):
        item_name = embedding_file.stem.replace('_embedding', '').replace('_text_embedding', '')
        embeddings[embedding_file.stem] = np.load(embedding_file)
    
    return embeddings

def search_clothing_hybrid(
    query: str,
    results_dir: str = "/home/ubuntu/my_closet",
    top_k: int = 3
) -> List[Dict]:
    """
    Search clothing items using hybrid image + text embeddings
    
    Args:
        query: Search query text (e.g., "cozy sweater", "denim pants")
        results_dir: Directory containing embeddings and clothing items
        top_k: Number of top results to return
    
    Returns:
        list: Top K results with similarity scores
    """
    
    print(f"🔍 Hybrid Fashion Search")
    print(f"📝 Query: '{query}'")
    print("=" * 60)
    
    results_path = Path(results_dir)
    
    # Load directories
    embeddings_dir = results_path / "embeddings"
    text_embeddings_dir = results_path / "text_embeddings"
    semantics_dir = results_path / "semantics"
    individual_items_dir = results_path / "items"
    
    # Check if directories exist
    if not embeddings_dir.exists():
        print("❌ No image embeddings found!")
        return []
    
    # Load FashionCLIP model
    print("🔄 Loading FashionCLIP model...")
    model, processor = load_fashionclip_model()
    
    # Generate query embedding
    print("🧠 Generating query embedding...")
    query_embedding = generate_query_embedding(query, model, processor)
    
    # Load all embeddings
    print("📂 Loading embeddings...")
    image_embeddings = load_embeddings_from_directory(embeddings_dir)
    text_embeddings = load_embeddings_from_directory(text_embeddings_dir) if text_embeddings_dir.exists() else {}
    
    print(f"   Found {len(image_embeddings)} image embeddings")
    print(f"   Found {len(text_embeddings)} text embeddings")
    
    # Compute hybrid similarities
    print("\n🔢 Computing similarities...")
    results = []
    
    for item_key in image_embeddings.keys():
        # Get base item name (without _embedding suffix)
        item_name = item_key.replace('_embedding', '')
        
        # Compute image similarity
        image_emb = image_embeddings[item_key]
        image_similarity = cosine_similarity(query_embedding, image_emb)
        
        # Compute text similarity if available
        text_key = f"{item_name}_text_embedding"
        text_similarity = 0.0
        has_text_embedding = False
        
        if text_key in text_embeddings:
            text_emb = text_embeddings[text_key]
            text_similarity = cosine_similarity(query_embedding, text_emb)
            has_text_embedding = True
        
        # Compute final hybrid score
        if has_text_embedding:
            final_score = (image_similarity + text_similarity) / 2.0
        else:
            final_score = image_similarity  # Fall back to image only
        
        # Load semantics if available
        semantics = {}
        if semantics_dir.exists():
            semantics_file = semantics_dir / f"{item_name}_semantics.json"
            if semantics_file.exists():
                with open(semantics_file, 'r') as f:
                    semantics = json.load(f)
        
        # Find image path
        image_path = None
        for img_file in individual_items_dir.glob(f"{item_name}.jpg"):
            image_path = str(img_file)
            break
        
        results.append({
            'item_name': item_name,
            'image_path': image_path,
            'image_similarity': float(image_similarity),
            'text_similarity': float(text_similarity) if has_text_embedding else None,
            'final_score': float(final_score),
            'has_text_embedding': has_text_embedding,
            'semantics': semantics
        })
    
    # Sort by final score
    results.sort(key=lambda x: x['final_score'], reverse=True)
    
    # Return top K
    top_results = results[:top_k]
    
    # Display results
    print(f"\n🏆 Top {len(top_results)} Results:")
    print("=" * 60)
    
    for i, result in enumerate(top_results, 1):
        print(f"\n{i}. {result['item_name']}")
        print(f"   📊 Final Score: {result['final_score']:.4f}")
        print(f"   🖼️  Image Similarity: {result['image_similarity']:.4f}")
        if result['has_text_embedding']:
            print(f"   📝 Text Similarity: {result['text_similarity']:.4f}")
        else:
            print(f"   📝 Text Similarity: N/A (no text embedding)")
        
        if result['semantics']:
            print(f"   👕 Type: {result['semantics'].get('type', 'N/A')}")
            print(f"   🎨 Color: {result['semantics'].get('primary_color', 'N/A')}")
            print(f"   🧵 Material: {result['semantics'].get('material', 'N/A')}")
            print(f"   ✨ Feel: {result['semantics'].get('feel', 'N/A')}")
        
        if result['image_path']:
            print(f"   📁 Path: {result['image_path']}")
    
    return top_results

def search_in_batch_results(
    query: str,
    batch_results_dir: str = "/home/ubuntu/my_closet",
    top_k: int = 3
) -> List[Dict]:
    """
    Search across all clothing items in unified closet
    
    Args:
        query: Search query text
        batch_results_dir: Directory containing closet items (default: my_closet)
        top_k: Number of top results to return
    
    Returns:
        list: Top K results across all items
    """
    
    print(f"🔍 Hybrid Fashion Search (Batch Results)")
    print(f"📝 Query: '{query}'")
    print("=" * 60)
    
    batch_path = Path(batch_results_dir)
    
    if not batch_path.exists():
        print("❌ Batch results directory not found!")
        return []
    
    # Load FashionCLIP model once
    print("🔄 Loading FashionCLIP model...")
    model, processor = load_fashionclip_model()
    
    # Generate query embedding
    print("🧠 Generating query embedding...")
    query_embedding = generate_query_embedding(query, model, processor)
    
    # Search through all embeddings in my_closet (flat structure)
    all_results = []
    
    embeddings_dir = batch_path / "embeddings"
    text_embeddings_dir = batch_path / "text_embeddings"
    semantics_dir = batch_path / "semantics"
    items_dir = batch_path / "items"
    
    if not embeddings_dir.exists():
        print("❌ No embeddings found in closet!")
        return []
    
    print(f"\n📂 Searching closet...")
    
    # Process all embeddings in flat structure
    for embedding_file in embeddings_dir.glob("*.npy"):
        # Parse filename: {source}_{timestamp}_{item_type}_embedding.npy
        item_name = embedding_file.stem.replace('_embedding', '')
        
        # Load image embedding
        image_emb = np.load(embedding_file)
        image_similarity = cosine_similarity(query_embedding, image_emb)
        
        # Try to load text embedding
        text_similarity = 0.0
        has_text_embedding = False
        
        if text_embeddings_dir.exists():
            text_emb_path = text_embeddings_dir / f"{item_name}_text_embedding.npy"
            if text_emb_path.exists():
                text_emb = np.load(text_emb_path)
                text_similarity = cosine_similarity(query_embedding, text_emb)
                has_text_embedding = True
        
        # Compute hybrid score
        if has_text_embedding:
            final_score = (image_similarity + text_similarity) / 2.0
        else:
            final_score = image_similarity
        
        # Load semantics
        semantics = {}
        if semantics_dir.exists():
            sem_path = semantics_dir / f"{item_name}_semantics.json"
            if sem_path.exists():
                with open(sem_path, 'r') as f:
                    semantics = json.load(f)
        
        # Find image path - now directly in items_dir
        image_path = None
        img_file = items_dir / f"{item_name}.jpg"
        if img_file.exists():
            image_path = str(img_file)
        
        # Extract outfit/source info from filename
        # Format: {source}_{timestamp}_{item_type}
        parts = item_name.split('_')
        outfit_info = "standalone"
        if len(parts) >= 3:
            # Everything before the last part (item_type) and timestamp is the source
            outfit_info = '_'.join(parts[:-2])  # Remove timestamp and item_type
        
        all_results.append({
            'item_name': item_name,
            'outfit': outfit_info,
            'image_path': image_path,
            'image_similarity': float(image_similarity),
            'text_similarity': float(text_similarity) if has_text_embedding else None,
            'final_score': float(final_score),
            'has_text_embedding': has_text_embedding,
            'semantics': semantics
        })
    
    # Sort by final score
    all_results.sort(key=lambda x: x['final_score'], reverse=True)
    
    # Return top K
    top_results = all_results[:top_k]
    
    # Display results
    print(f"\n🏆 Top {len(top_results)} Results Across All Outfits:")
    print("=" * 60)
    
    for i, result in enumerate(top_results, 1):
        print(f"\n{i}. {result['item_name']} (from {result['outfit']} outfit)")
        print(f"   📊 Final Score: {result['final_score']:.4f}")
        print(f"   🖼️  Image Similarity: {result['image_similarity']:.4f}")
        if result['has_text_embedding']:
            print(f"   📝 Text Similarity: {result['text_similarity']:.4f}")
        else:
            print(f"   📝 Text Similarity: N/A")
        
        if result['semantics']:
            print(f"   👕 Type: {result['semantics'].get('type', 'N/A')}")
            print(f"   🎨 Color: {result['semantics'].get('primary_color', 'N/A')}")
            print(f"   🧵 Material: {result['semantics'].get('material', 'N/A')}")
            print(f"   ✨ Feel: {result['semantics'].get('feel', 'N/A')}")
        
        if result['image_path']:
            print(f"   📁 Path: {result['image_path']}")
    
    return top_results

def main():
    """Interactive search interface"""
    import sys
    
    print("👔 Hybrid Fashion Search System")
    print("=" * 60)
    print("Search clothing items using natural language!")
    print("Examples: 'cozy sweater', 'denim pants', 'formal shirt'\n")
    
    # Determine search mode
    if '--batch' in sys.argv:
        search_func = search_in_batch_results
        print("🔍 Mode: Batch Results Search\n")
    else:
        search_func = search_clothing_hybrid
        print("🔍 Mode: Single Results Search\n")
    
    # Get query
    if len(sys.argv) > 1 and sys.argv[1] != '--batch':
        query = ' '.join([arg for arg in sys.argv[1:] if arg != '--batch'])
    else:
        query = input("Enter your search query: ").strip()
    
    if not query:
        print("❌ No query provided!")
        sys.exit(1)
    
    # Perform search
    results = search_func(query, top_k=3)
    
    if not results:
        print("\n❌ No results found!")
    else:
        print(f"\n✅ Found {len(results)} matching items!")

if __name__ == "__main__":
    main()
