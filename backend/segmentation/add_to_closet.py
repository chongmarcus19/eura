"""
Complete Person Detection + Clothing Segmentation Pipeline
1. Runs person detection using Detectron2
2. Runs clothing segmentation on detected person using SegFormer B2
3. Includes automatic cleanup of previous results
4. Accepts command-line parameters for input image
"""

import subprocess
import sys
import argparse
import os
import numpy as np
from pathlib import Path
import shutil

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv('/home/ubuntu/.env')
except ImportError:
    pass

# Import fashionclip analysis for embedding generation
sys.path.append('/home/ubuntu')
sys.path.append('/home/ubuntu/fashionclip')
from fashionclip.fashionclip_analysis import analyze_clothing_item
from fashionclip.openai_semantic_analysis import analyze_clothing_with_openai
from fashionclip.text_embedding_generator import generate_text_embeddings_from_semantics, load_fashionclip_model

def cleanup_all_results():
    """Clean up all previous results"""
    cleanup_dirs = [
        "/home/ubuntu/clothing_segmentation_results"
    ]
    
    print("🧹 Cleaning up all previous results...")
    
    for dir_path in cleanup_dirs:
        if Path(dir_path).exists():
            try:
                # Remove all files in the directory
                for item in Path(dir_path).rglob('*'):
                    if item.is_file():
                        item.unlink()
                        
                # Remove empty subdirectories
                for item in Path(dir_path).rglob('*'):
                    if item.is_dir() and not any(item.iterdir()):
                        item.rmdir()
                        
                print(f"   ✅ Cleaned: {dir_path}")
                
            except Exception as e:
                print(f"   ⚠️  Warning: Could not clean {dir_path}: {e}")
        else:
            print(f"   📁 Directory doesn't exist: {dir_path}")
    
    print("✨ Cleanup completed!")

def cleanup_unwanted_files(results_dir, input_stem):
    """Clean up unwanted visualization and person cutout files"""
    results_path = Path(results_dir)
    
    # Files to remove
    unwanted_patterns = [
        "*_person_*.jpg",  # Person cutout files
        "segmentation_visualization.jpg",  # Visualization files
        "detectron_frame_clothing_*.jpg",  # Clothing visualization files
        "detectron_frame_clothing_*.png",  # Clothing visualization files
    ]
    
    removed_count = 0
    for pattern in unwanted_patterns:
        for file_path in results_path.glob(pattern):
            if file_path.is_file():
                file_path.unlink()
                print(f"   🗑️  Removed: {file_path.name}")
                removed_count += 1
    
    print(f"   ✅ Cleaned up {removed_count} unwanted files")

def copy_to_my_closet(results_dir, input_stem):
    """Copy results to the unified my_closet directory with timestamped unique names"""
    from datetime import datetime
    import json
    
    results_path = Path(results_dir)
    my_closet = Path("/home/ubuntu/my_closet")
    
    # Generate timestamp for unique naming
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = f"{input_stem}_{timestamp}"
    
    print(f"\n👔 Adding items to closet (prefix: {prefix})...")
    
    items_copied = 0
    embeddings_copied = 0
    text_embeddings_copied = 0
    semantics_copied = 0
    
    # Copy individual items
    individual_items_dir = results_path / "individual_items"
    if individual_items_dir.exists():
        for item_file in individual_items_dir.glob("clothing_item_*.jpg"):
            # Extract item type from filename (e.g., "04_upper_clothes" from "clothing_item_04_upper_clothes.jpg")
            item_type = item_file.stem.replace("clothing_item_", "")
            new_name = f"{prefix}_{item_type}.jpg"
            dest_path = my_closet / "items" / new_name
            shutil.copy2(item_file, dest_path)
            items_copied += 1
    
    # Copy embeddings
    embeddings_dir = results_path / "embeddings"
    if embeddings_dir.exists():
        for embedding_file in embeddings_dir.glob("*.npy"):
            item_type = embedding_file.stem.replace("clothing_item_", "").replace("_embedding", "")
            new_name = f"{prefix}_{item_type}_embedding.npy"
            dest_path = my_closet / "embeddings" / new_name
            shutil.copy2(embedding_file, dest_path)
            embeddings_copied += 1
    
    # Copy text embeddings
    text_embeddings_dir = results_path / "text_embeddings"
    if text_embeddings_dir.exists():
        for text_embedding_file in text_embeddings_dir.glob("*.npy"):
            item_type = text_embedding_file.stem.replace("clothing_item_", "").replace("_text_embedding", "")
            new_name = f"{prefix}_{item_type}_text_embedding.npy"
            dest_path = my_closet / "text_embeddings" / new_name
            shutil.copy2(text_embedding_file, dest_path)
            text_embeddings_copied += 1
    
    # Copy semantics
    semantics_dir = results_path / "semantics"
    if semantics_dir.exists():
        for semantics_file in semantics_dir.glob("*.json"):
            item_type = semantics_file.stem.replace("clothing_item_", "").replace("_semantics", "")
            new_name = f"{prefix}_{item_type}_semantics.json"
            dest_path = my_closet / "semantics" / new_name
            shutil.copy2(semantics_file, dest_path)
            semantics_copied += 1
    
    # Update metadata.json to track this outfit
    metadata_file = my_closet / "metadata.json"
    if metadata_file.exists():
        with open(metadata_file, 'r') as f:
            metadata = json.load(f)
    else:
        metadata = {"outfits": [], "standalone_items": []}
    
    # Find all items for this outfit
    outfit_items = list((my_closet / "items").glob(f"{prefix}_*.jpg"))
    item_names = [item.name for item in outfit_items]
    
    # Add outfit entry
    outfit_entry = {
        "id": prefix,
        "source_image": input_stem,
        "items": item_names,
        "added_date": datetime.now().isoformat(),
        "item_count": len(item_names)
    }
    metadata["outfits"].append(outfit_entry)
    
    # Save updated metadata
    with open(metadata_file, 'w') as f:
        json.dump(metadata, f, indent=2)
    
    print(f"   📦 Copied to closet:")
    print(f"      👕 Items: {items_copied}")
    print(f"      🧠 Embeddings: {embeddings_copied}")
    print(f"      📝 Text embeddings: {text_embeddings_copied}")
    print(f"      📋 Semantics: {semantics_copied}")
    print(f"   ✅ Added to closet as outfit: {prefix}")
    
    return items_copied

def generate_embeddings_for_items(results_dir, input_stem):
    """Generate FashionCLIP embeddings (both image and text) for segmented clothing items"""
    
    results_path = Path(results_dir)
    individual_items_dir = results_path / "individual_items"
    
    if not individual_items_dir.exists():
        print("   ⚠️  No individual items found for embedding generation")
        return 0
    
    # Create embeddings directories
    embeddings_dir = results_path / "embeddings"
    text_embeddings_dir = results_path / "text_embeddings"
    semantics_dir = results_path / "semantics"
    embeddings_dir.mkdir(exist_ok=True)
    text_embeddings_dir.mkdir(exist_ok=True)
    semantics_dir.mkdir(exist_ok=True)
    
    # Load FashionCLIP model once for efficiency
    print("   🔄 Loading FashionCLIP model...")
    fashionclip_model, fashionclip_processor = load_fashionclip_model()
    
    embedding_count = 0
    for item_file in individual_items_dir.glob("clothing_item_*.jpg"):
        try:
            print(f"   🔍 Analyzing: {item_file.name}")
            
            # Step 1: Generate image embedding using FashionCLIP with category prediction
            results = analyze_clothing_item(str(item_file), save_embedding=False)
            
            if results['success']:
                # Save image embedding
                embedding_filename = item_file.stem + "_embedding.npy"
                embedding_path = embeddings_dir / embedding_filename
                np.save(embedding_path, np.array(results['embedding']))
                
                print(f"      ✅ Image: {results['predicted_category']} (conf: {results['confidence']:.3f})")
                
                # Step 2: Generate text semantics using OpenAI
                print(f"      🤖 OpenAI: Analyzing semantics...")
                semantic_result = analyze_clothing_with_openai(str(item_file))
                
                if semantic_result['success']:
                    # Save semantics as JSON
                    import json
                    semantics_filename = item_file.stem + "_semantics.json"
                    semantics_path = semantics_dir / semantics_filename
                    with open(semantics_path, 'w') as f:
                        json.dump(semantic_result['semantics'], f, indent=2)
                    
                    print(f"      ✅ Semantics: {semantic_result['description'][:60]}...")
                    
                    # Step 3: Generate text embedding from semantics
                    text_embedding_result = generate_text_embeddings_from_semantics(
                        semantic_result, fashionclip_model, fashionclip_processor
                    )
                    
                    if text_embedding_result['success']:
                        # Save text embedding
                        text_embedding_filename = item_file.stem + "_text_embedding.npy"
                        text_embedding_path = text_embeddings_dir / text_embedding_filename
                        np.save(text_embedding_path, text_embedding_result['text_embedding'])
                        
                        print(f"      ✅ Text embedding generated")
                    else:
                        print(f"      ⚠️  Text embedding failed: {text_embedding_result['error']}")
                else:
                    print(f"      ⚠️  OpenAI analysis failed: {semantic_result.get('error', 'Unknown error')}")
                
                embedding_count += 1
                
            else:
                print(f"      ❌ Image analysis failed: {results['error']}")
                
        except Exception as e:
            print(f"      ❌ Exception analyzing {item_file.name}: {e}")
    
    print(f"   💾 Generated {embedding_count} complete embedding sets (image + text)")
    return embedding_count

def run_complete_pipeline(input_image_path=None, confidence=0.5, generate_embeddings=True):
    """
    Run the complete segmentation pipeline with optional embedding generation
    
    Args:
        input_image_path: Path to input image (default: /home/ubuntu/Detectron_frame.jpg)
        confidence: Detection confidence threshold (default: 0.5)
        generate_embeddings: Whether to generate FashionCLIP embeddings (default: True)
    
    Returns:
        dict: Results containing paths to generated files
    """
    
    # Set default input image if not provided
    if input_image_path is None:
        input_image_path = "/home/ubuntu/Detectron_frame.jpg"
    
    # Validate input image exists
    if not Path(input_image_path).exists():
        raise FileNotFoundError(f"Input image not found: {input_image_path}")
    
    # Get input image stem for generating output filenames
    input_stem = Path(input_image_path).stem
    
    # Clean up all previous results first
    cleanup_all_results()
    
    print(f"\n🚀 Starting Complete Person Detection + Clothing Segmentation Pipeline")
    print(f"📷 Input image: {input_image_path}")
    print(f"🎯 Confidence: {confidence}")
    print("=" * 70)
    
    try:
        # Step 1: Run person segmentation with parameters
        print("\n👤 Step 1: Running person segmentation...")
        results_dir = "/home/ubuntu/clothing_segmentation_results"
        
        result1 = subprocess.run([
            sys.executable, "/home/ubuntu/segmentation/person_segmentation.py", 
            "--input", input_image_path,
            "--output", results_dir,
            "--confidence", str(confidence)
        ], capture_output=True, text=True)
        
        if result1.returncode != 0:
            print("❌ Person segmentation failed!")
            print("STDOUT:", result1.stdout)
            print("STDERR:", result1.stderr)
            return None
        
        print("✅ Person segmentation completed successfully!")
        
        # Find the person cutout file (should be only one now with new selection logic)
        results_path = Path(results_dir)
        person_cutouts = list(results_path.glob(f"{input_stem}_person_*.jpg"))
        
        if not person_cutouts:
            print(f"❌ No person cutout found in {results_dir}")
            return None
        
        person_cutout = str(person_cutouts[0])  # Take the first (and should be only) one
        print(f"✅ Person cutout created: {Path(person_cutout).name}")
        
        # Step 2: Run clothing segmentation
        print("\n👕 Step 2: Running clothing segmentation...")
        result2 = subprocess.run([
            sys.executable, "/home/ubuntu/segmentation/clothing_segmentation.py",
            "--input", person_cutout
        ], capture_output=True, text=True)
        
        if result2.returncode != 0:
            print("❌ Clothing segmentation failed!")
            print("STDOUT:", result2.stdout)
            print("STDERR:", result2.stderr)
            return None
        
        print("✅ Clothing segmentation completed successfully!")
        
        # Step 3: Generate embeddings (if requested)
        embeddings_generated = 0
        if generate_embeddings:
            print("\n🧠 Step 3: Generating FashionCLIP embeddings...")
            embeddings_generated = generate_embeddings_for_items(results_dir, input_stem)
        
        # Clean up unwanted files
        print("\n🗑️  Cleaning up unwanted files...")
        cleanup_unwanted_files(results_dir, input_stem)
        
        # Copy to unified closet
        copy_to_my_closet(results_dir, input_stem)
        
        # Collect results
        results = {
            'person_cutout': person_cutout,
            'segmentation_results': '/home/ubuntu/clothing_segmentation_results',
            'overlay_image': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_overlay.jpg',
            'comparison_image': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_comparison.jpg',
            'colored_segmentation': f'/home/ubuntu/clothing_segmentation_results/{input_stem}_clothing_colored_segmentation.jpg'
        }
        
        # Show results summary
        print("\n📊 Pipeline Results Summary:")
        print("=" * 50)
        
        # Check clothing_segmentation_results
        clothing_dir = Path("/home/ubuntu/clothing_segmentation_results")
        if clothing_dir.exists():
            individual_dir = clothing_dir / "individual_items"
            individual_files = list(individual_dir.glob("*")) if individual_dir.exists() else []
            
            # Filter for only upper clothes and pants
            upper_clothes_files = [f for f in individual_files if "upper_clothes" in f.name]
            pants_files = [f for f in individual_files if "pants" in f.name]
            
            print(f"� Upper clothes: {len(upper_clothes_files)} files")
            for file in upper_clothes_files:
                print(f"   - {file.name}")
            
            print(f"� Pants: {len(pants_files)} files")
            for file in pants_files:
                print(f"   - {file.name}")
            
            print(f"\n📂 Total clothing items: {len(upper_clothes_files) + len(pants_files)} (upper clothes & pants only)")
            
            # Show embeddings if generated
            if generate_embeddings and embeddings_generated > 0:
                embeddings_dir = clothing_dir / "embeddings"
                text_embeddings_dir = clothing_dir / "text_embeddings"
                if embeddings_dir.exists():
                    embedding_files = list(embeddings_dir.glob("*.npy"))
                    print(f"🧠 Image embeddings: {len(embedding_files)} files")
                if text_embeddings_dir.exists():
                    text_embedding_files = list(text_embeddings_dir.glob("*.npy"))
                    print(f"📝 Text embeddings: {len(text_embedding_files)} files")
        
        print(f"\n🎉 Complete pipeline finished successfully!")
        if generate_embeddings:
            print(f"📁 Results saved in: /home/ubuntu/clothing_segmentation_results/")
        else:
            print(f"📁 Results saved in: /home/ubuntu/clothing_segmentation_results/individual_items/")
        
        return results
        
    except Exception as e:
        print(f"❌ Pipeline failed with error: {e}")
        return None

def main():
    """Main function with command-line argument parsing"""
    parser = argparse.ArgumentParser(description="Complete Person Detection + Clothing Segmentation Pipeline")
    parser.add_argument("--input", "-i", 
                       default="/home/ubuntu/Detectron_frame.jpg",
                       help="Path to input image (default: /home/ubuntu/Detectron_frame.jpg)")
    parser.add_argument("--confidence", "-c", 
                       type=float, default=0.5,
                       help="Detection confidence threshold (default: 0.5)")
    parser.add_argument("--embeddings", "-e", 
                       action="store_true", default=False,
                       help="Generate FashionCLIP embeddings for segmented items")
    
    args = parser.parse_args()
    
    results = run_complete_pipeline(args.input, args.confidence, args.embeddings)
    
    if results is None:
        print("\n💥 Pipeline failed. Check error messages above.")
        sys.exit(1)
    else:
        print(f"\n✅ Pipeline completed successfully!")
        # Print results for programmatic access
        import json
        print(f"\n📋 Results JSON:")
        print(json.dumps(results, indent=2))

if __name__ == "__main__":
    main()