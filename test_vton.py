#!/usr/bin/env python3
"""
Test script for OOTDiffusion Virtual Try-On via Replicate API
This is a standalone test - does not affect the main codebase
"""

import os
import sys
from pathlib import Path
import requests
from PIL import Image

# Check if replicate is installed
try:
    import replicate
except ImportError:
    print("❌ Replicate library not found. Install with: pip install replicate")
    sys.exit(1)

# Paths to test images
AVATAR_PATH = Path("/home/ubuntu/Mira/backend/data/items/avatar.jpg")
GARMENT_PATH = Path("/home/ubuntu/Mira/backend/data/items/grey_fit_20251021_003907_04_upper_clothes.jpg")
OUTPUT_DIR = Path("/home/ubuntu/Mira/backend/services/visualization/outputs")

# Ensure output directory exists
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

def main():
    print("🧪 OOTDiffusion Virtual Try-On Test")
    print("=" * 50)
    
    # Validate input files exist
    if not AVATAR_PATH.exists():
        print(f"❌ Avatar not found: {AVATAR_PATH}")
        return
    
    if not GARMENT_PATH.exists():
        print(f"❌ Garment not found: {GARMENT_PATH}")
        return
    
    print(f"✅ Avatar: {AVATAR_PATH.name}")
    print(f"✅ Garment: {GARMENT_PATH.name}")
    
    # API token (hardcoded for testing)
    api_token = "r8_EN3zwSftYY3YqS5CyhDmuPp0TwaFi1c2lE0GD"
    
    # Initialize Replicate client
    client = replicate.Client(api_token=api_token)
    
    print("\n🚀 Running virtual try-on...")
    print("   Model: yisol/idm-vton")
    print("   This may take 10-30 seconds...\n")
    
    try:
        # Run VTON using IDM-VTON (more widely available)
        output = client.run(
            "yisol/idm-vton:c871bb9b046607b680449ecbae55fd8c6d945e0a1948644bf2361b3d021d3ff4",
            input={
                "human_img": open(AVATAR_PATH, "rb"),
                "garm_img": open(GARMENT_PATH, "rb"),
                "garment_des": "grey casual top",
                "is_checked": True,
                "is_checked_crop": False,
                "denoise_steps": 30,
                "seed": 42
            }
        )
        
        print(f"✅ Generation complete!")
        print(f"📸 Result URL: {output}")
        
        # Download the result
        if output:
            print("\n📥 Downloading result...")
            response = requests.get(str(output))
            
            if response.status_code == 200:
                output_path = OUTPUT_DIR / "vton_test_result.png"
                with open(output_path, "wb") as f:
                    f.write(response.content)
                
                print(f"💾 Saved to: {output_path}")
                
                # Display image info
                img = Image.open(output_path)
                print(f"   Size: {img.size}")
                print(f"   Format: {img.format}")
                print(f"   Mode: {img.mode}")
            else:
                print(f"❌ Failed to download result: HTTP {response.status_code}")
        
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
