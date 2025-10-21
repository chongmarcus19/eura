#!/usr/bin/env python3
"""
Fixed Batch Clothing Processor
==============================
Processes all images in clothing_images using add_to_closet.py
Creates organized outputs for each clothing fit type.
"""

import subprocess
import sys
import shutil
from pathlib import Path
from datetime import datetime

def process_all_clothing_images():
    """Process all images in clothing_images directory using add_to_closet.py"""
    
    print("🚀 Batch Clothing Images Processor")
    print("=" * 70)
    print("📁 All items will be added to: /home/ubuntu/my_closet/")
    print()
    
    # Setup paths
    clothing_images_dir = Path("/home/ubuntu/clothing_images")
    my_closet_dir = Path("/home/ubuntu/my_closet")
    temp_results_dir = Path("/home/ubuntu/clothing_segmentation_results")
    
    # Validate input directory
    if not clothing_images_dir.exists():
        print(f"❌ Clothing images directory not found: {clothing_images_dir}")
        return
    
    # Get all image files
    image_extensions = ['.jpg', '.jpeg', '.png', '.bmp']
    image_files = []
    for ext in image_extensions:
        image_files.extend(clothing_images_dir.glob(f"*{ext}"))
        image_files.extend(clothing_images_dir.glob(f"*{ext.upper()}"))
    
    if not image_files:
        print(f"❌ No image files found in {clothing_images_dir}")
        return
    
    print(f"📁 Found {len(image_files)} images to process")
    
    # Track results
    all_results = []
    successful = 0
    failed = 0
    
    # Process each image
    for i, image_file in enumerate(image_files, 1):
        image_name = image_file.stem  # e.g., 'kango_fit'
        fit_type = image_name.replace('_fit', '')  # e.g., 'kango'
        
        print(f"\n{'='*15} Processing {i}/{len(image_files)}: {image_name} {'='*15}")
        
        try:
            # Run the complete pipeline (which now adds to my_closet automatically)
            success = run_pipeline_for_image(str(image_file), confidence=0.7)
            
            if success:
                print(f"✅ Successfully processed and added to closet: {fit_type}")
                successful += 1
                
                all_results.append({
                    'image_name': image_name,
                    'fit_type': fit_type,
                    'success': True,
                    'timestamp': datetime.now().isoformat()
                })
            else:
                print(f"❌ Pipeline failed for: {image_name}")
                failed += 1
                
                all_results.append({
                    'image_name': image_name,
                    'fit_type': fit_type,
                    'success': False,
                    'error': 'Pipeline execution failed',
                    'timestamp': datetime.now().isoformat()
                })
                
        except Exception as e:
            print(f"❌ Exception processing {image_name}: {e}")
            failed += 1
            
            all_results.append({
                'image_name': image_name,
                'fit_type': fit_type,
                'success': False,
                'error': str(e),
                'timestamp': datetime.now().isoformat()
            })
    
    # Create final summary
    print_final_summary(successful, failed, len(image_files), my_closet_dir)

def run_pipeline_for_image(image_path, confidence=0.7):
    """Run add_to_closet.py for a single image"""
    
    print(f"🚀 Running pipeline for: {Path(image_path).name}")
    
    try:
        cmd = [
            sys.executable, "/home/ubuntu/segmentation/add_to_closet.py",
            "--input", image_path,
            "--confidence", str(confidence),
            "--embeddings"  # Always generate embeddings in batch mode
        ]
        
        # Run with timeout
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        
        if result.returncode == 0:
            print("   ✅ Pipeline completed successfully")
            return True
        else:
            print("   ❌ Pipeline failed")
            print(f"   STDERR: {result.stderr[-200:]}")  # Last 200 chars
            return False
            
    except subprocess.TimeoutExpired:
        print("   ❌ Pipeline timed out (5 minutes)")
        return False
    except Exception as e:
        print(f"   ❌ Pipeline exception: {e}")
        return False

# Note: organize_results() and create_output_directories() functions removed
# as add_to_closet.py now handles copying directly to my_closet/

def print_final_summary(successful, failed, total, batch_results_dir):
    """Print final processing summary"""
    
    print(f"\n📊 Batch Processing Complete!")
    print("=" * 70)
    print(f"✅ Successful: {successful}")
    print(f"❌ Failed: {failed}")
    print(f"📈 Success rate: {successful/total*100:.1f}%")
    print(f"📁 All items added to: {batch_results_dir}")
    
    # Show what was created in my_closet
    print(f"\n📂 Closet Contents:")
    
    # Check items
    items_dir = batch_results_dir / "items"
    if items_dir.exists():
        image_count = len(list(items_dir.glob("*.jpg")))
        print(f"   👕 Individual clothing items: {image_count} files")
    
    # Check embeddings
    embeddings_dir = batch_results_dir / "embeddings"
    if embeddings_dir.exists():
        embedding_count = len(list(embeddings_dir.glob("*.npy")))
        print(f"   🧠 FashionCLIP image embeddings: {embedding_count} files")
    
    # Check text embeddings
    text_embeddings_dir = batch_results_dir / "text_embeddings"
    if text_embeddings_dir.exists():
        text_count = len(list(text_embeddings_dir.glob("*.npy")))
        print(f"   📝 FashionCLIP text embeddings: {text_count} files")
    
    # Check semantics
    semantics_dir = batch_results_dir / "semantics"
    if semantics_dir.exists():
        semantics_count = len(list(semantics_dir.glob("*.json")))
        print(f"   📋 OpenAI semantics: {semantics_count} files")
    
    # Check metadata
    metadata_file = batch_results_dir / "metadata.json"
    if metadata_file.exists():
        import json
        with open(metadata_file, 'r') as f:
            metadata = json.load(f)
        print(f"   🗂️  Outfits tracked: {len(metadata.get('outfits', []))}")
    
    print(f"\n🎉 All clothing images added to your closet!")
    
def main():
    """Main entry point"""
    process_all_clothing_images()

if __name__ == "__main__":
    main()