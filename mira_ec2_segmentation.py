#!/usr/bin/env python3
"""
Mira EC2 Segmentation Client (Secure Version)
Sends frame images to EC2 instance for Detectron2 + DeepFashion2 segmentation
and saves the segmented results locally.
Includes API key authentication.
"""

import os
import sys
import requests
from pathlib import Path
from typing import Optional, List
import json
from datetime import datetime
import argparse
import zipfile
import io

def load_env_file(env_path=".env"):
    """Load environment variables from .env file"""
    if not Path(env_path).exists():
        print(f"Warning: .env file not found at {env_path}", file=sys.stderr)
        return
    
    with open(env_path, 'r') as file:
        for line in file:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                # Remove quotes if present
                if value.startswith('"') and value.endswith('"'):
                    value = value[1:-1]
                os.environ[key] = value

def get_latest_frame(frames_dir: str) -> Optional[Path]:
    """
    Find the most recent frame image in the frames directory
    
    Args:
        frames_dir: Directory containing frame images
        
    Returns:
        Path to the most recent frame or None if no frames found
    """
    frames_path = Path(frames_dir)
    if not frames_path.exists():
        print(f"Frames directory not found: {frames_dir}")
        return None
    
    # Find all image files
    image_extensions = {'.jpg', '.jpeg', '.png', '.bmp'}
    frame_files = [f for f in frames_path.iterdir() 
                   if f.is_file() and f.suffix.lower() in image_extensions]
    
    if not frame_files:
        print(f"No frame images found in {frames_dir}")
        return None
    
    # Return the most recent file
    latest_frame = max(frame_files, key=lambda f: f.stat().st_mtime)
    return latest_frame

def get_all_frames(frames_dir: str) -> List[Path]:
    """
    Get all frame images in the frames directory
    
    Args:
        frames_dir: Directory containing frame images
        
    Returns:
        List of frame file paths
    """
    frames_path = Path(frames_dir)
    if not frames_path.exists():
        print(f"Frames directory not found: {frames_dir}")
        return []
    
    # Find all image files
    image_extensions = {'.jpg', '.jpeg', '.png', '.bmp'}
    frame_files = [f for f in frames_path.iterdir() 
                   if f.is_file() and f.suffix.lower() in image_extensions]
    
    # Sort by modification time (newest first)
    frame_files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return frame_files

def send_frame_for_segmentation(image_path: Path, ec2_url: str, api_key: str, timeout: int = 60) -> Optional[bytes]:
    """
    Send frame image to EC2 instance for segmentation
    
    Args:
        image_path: Path to the frame image
        ec2_url: URL of the EC2 segmentation endpoint
        api_key: API key for authentication
        timeout: Request timeout in seconds (increased for processing time)
        
    Returns:
        Raw zip file bytes containing clothing cutouts or None if failed
    """
    try:
        print(f"📤 Sending frame to EC2: {image_path.name}")
        print(f"   URL: {ec2_url}")
        print(f"   🔐 Using API key: {api_key[:15]}...")
        
        # Read image file as bytes
        with open(image_path, 'rb') as image_file:
            image_data = image_file.read()
        
        # Prepare multipart form data
        files = {
            'image': (image_path.name, image_data, 'image/jpeg')
        }
        
        # Optional: Add additional parameters including API key
        data = {
            'format': 'image',  # Request zip with cutouts
            'confidence': '0.5',  # Segmentation confidence threshold
            'api_key': api_key  # API key for authentication
        }
        
        # Also send API key in headers (preferred method)
        headers = {
            'X-API-Key': api_key
        }
        
        # Send POST request to EC2
        print(f"   Sending {len(image_data)} bytes...")
        print(f"   ⏳ Processing may take 20-30 seconds...")
        response = requests.post(
            ec2_url,
            files=files,
            data=data,
            headers=headers,
            timeout=timeout
        )
        
        # Check response status
        if response.status_code == 200:
            # Check if response is a zip file
            content_type = response.headers.get('content-type', '')
            if 'zip' in content_type or 'application/zip' in content_type:
                print(f"   ✅ Segmentation successful! Received zip file ({len(response.content)} bytes)")
                return response.content
            else:
                print(f"   ⚠️  Warning: Expected zip file but got {content_type}")
                print(f"   Received {len(response.content)} bytes")
                return response.content
        elif response.status_code == 401:
            print(f"   🔐 Authentication failed: API key required")
            return None
        elif response.status_code == 403:
            print(f"   🔐 Authentication failed: Invalid API key")
            return None
        else:
            print(f"   ❌ Segmentation failed: HTTP {response.status_code}")
            print(f"   Response: {response.text[:200]}")
            return None
            
    except requests.exceptions.Timeout:
        print(f"   ⏰ Request timed out after {timeout} seconds")
        print(f"   💡 Try increasing timeout with --timeout parameter")
        return None
    except requests.exceptions.ConnectionError:
        print(f"   🔌 Connection error: Could not reach {ec2_url}")
        return None
    except Exception as e:
        print(f"   ❌ Error sending frame: {e}")
        return None

def save_segmented_cutouts(zip_data: bytes, original_path: Path, output_dir: str) -> Optional[List[Path]]:
    """
    Extract and save clothing cutouts from zip file
    
    Args:
        zip_data: Raw zip file bytes from EC2 response
        original_path: Path to the original frame
        output_dir: Directory to save segmented images
        
    Returns:
        List of paths to saved cutout images or None if failed
    """
    try:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        
        # Generate output subdirectory
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        original_stem = original_path.stem
        cutouts_subdir = output_path / f"{original_stem}_cutouts_{timestamp}"
        cutouts_subdir.mkdir(exist_ok=True)
        
        # Extract zip file
        saved_files = []
        with zipfile.ZipFile(io.BytesIO(zip_data), 'r') as zip_file:
            # List contents
            file_list = zip_file.namelist()
            print(f"   📦 Zip contains {len(file_list)} clothing items:")
            
            for filename in file_list:
                if filename.endswith('.jpg'):
                    # Extract and save each cutout
                    cutout_data = zip_file.read(filename)
                    cutout_path = cutouts_subdir / filename
                    
                    with open(cutout_path, 'wb') as f:
                        f.write(cutout_data)
                    
                    saved_files.append(cutout_path)
                    
                    # Extract clothing item name from filename
                    item_name = filename.replace('clothing_item_', '').replace('.jpg', '')
                    item_name = item_name.replace('_', ' ').title()
                    print(f"     - {item_name}")
        
        print(f"   💾 Saved {len(saved_files)} cutouts to: {cutouts_subdir}")
        return saved_files
        
    except zipfile.BadZipFile:
        print(f"   ❌ Error: Received data is not a valid zip file")
        # Try to save as regular file for debugging
        debug_file = output_path / f"debug_response_{timestamp}.bin"
        with open(debug_file, 'wb') as f:
            f.write(zip_data)
        print(f"   💾 Saved raw response for debugging: {debug_file}")
        return None
    except Exception as e:
        print(f"   ❌ Error extracting cutouts: {e}")
        return None

def process_frame_segmentation(frame_path: Path, ec2_url: str, api_key: str, output_dir: str) -> dict:
    """
    Process a single frame through EC2 segmentation
    
    Args:
        frame_path: Path to the frame image
        ec2_url: EC2 segmentation endpoint URL
        api_key: API key for authentication
        output_dir: Directory to save results
        
    Returns:
        Dictionary with processing results
    """
    result = {
        'input_frame': str(frame_path),
        'success': False,
        'cutout_files': [],
        'cutouts_directory': None,
        'error': None,
        'timestamp': datetime.now().isoformat()
    }
    
    try:
        # Send frame for segmentation
        zip_data = send_frame_for_segmentation(frame_path, ec2_url, api_key)
        
        if zip_data:
            # Extract and save cutouts from zip
            saved_files = save_segmented_cutouts(zip_data, frame_path, output_dir)
            
            if saved_files:
                result['success'] = True
                result['cutout_files'] = [str(f) for f in saved_files]
                result['cutouts_directory'] = str(saved_files[0].parent) if saved_files else None
                result['num_cutouts'] = len(saved_files)
            else:
                result['error'] = "Failed to extract clothing cutouts from zip"
        else:
            result['error'] = "Failed to get segmentation from EC2"
            
    except Exception as e:
        result['error'] = str(e)
    
    return result

def main():
    """Main function for EC2 segmentation client"""
    parser = argparse.ArgumentParser(description="Mira EC2 Segmentation Client (Secure)")
    parser.add_argument("--input", "-i", help="Specific frame image to process")
    parser.add_argument("--all", "-a", action="store_true", help="Process all frames in directory")
    parser.add_argument("--url", help="EC2 segmentation endpoint URL")
    parser.add_argument("--api-key", help="API key for authentication")
    parser.add_argument("--output", "-o", help="Output directory for segmented images")
    parser.add_argument("--timeout", type=int, default=60, help="Request timeout in seconds (default: 60)")
    
    args = parser.parse_args()
    
    print("🌐 Mira EC2 Segmentation Client (Secure)")
    print("=" * 45)
    
    # Load environment variables
    load_env_file()
    
    # Get configuration
    frames_dir = os.getenv('FRAMES_OUTPUT_DIR', 'frames')
    ec2_url = args.url or os.getenv('EC2_SEGMENTATION_URL')
    api_key = args.api_key or os.getenv('MIRA_API_KEY')
    output_dir = args.output or os.getenv('SEGMENTED_OUTPUT_DIR', 'segmented')
    
    if not ec2_url:
        print("❌ Error: EC2_SEGMENTATION_URL not configured")
        print("Please set EC2_SEGMENTATION_URL in .env file or use --url argument")
        return 1
    
    if not api_key:
        print("❌ Error: MIRA_API_KEY not configured")
        print("Please set MIRA_API_KEY in .env file or use --api-key argument")
        return 1
    
    print(f"📁 Frames directory: {frames_dir}")
    print(f"🌐 EC2 endpoint: {ec2_url}")
    print(f"🔐 API key: {api_key[:15]}...")
    print(f"💾 Output directory: {output_dir}")
    print()
    
    try:
        if args.input:
            # Process specific frame
            frame_path = Path(args.input)
            if not frame_path.exists():
                print(f"❌ Frame not found: {frame_path}")
                return 1
            
            print(f"🖼️  Processing single frame: {frame_path.name}")
            result = process_frame_segmentation(frame_path, ec2_url, api_key, output_dir)
            
            if result['success']:
                print("✅ Segmentation completed successfully!")
                print(f"📁 Cutouts directory: {result['cutouts_directory']}")
                print(f"👕 Found {result['num_cutouts']} clothing items")
            else:
                print(f"❌ Segmentation failed: {result['error']}")
                return 1
                
        elif args.all:
            # Process all frames
            frames = get_all_frames(frames_dir)
            if not frames:
                print("❌ No frames found to process")
                return 1
            
            print(f"🖼️  Processing {len(frames)} frames...")
            
            results = []
            for i, frame_path in enumerate(frames, 1):
                print(f"\n[{i}/{len(frames)}] Processing: {frame_path.name}")
                result = process_frame_segmentation(frame_path, ec2_url, api_key, output_dir)
                results.append(result)
                
                if not result['success']:
                    print(f"⚠️  Warning: Failed to process {frame_path.name}: {result['error']}")
            
            # Summary
            successful = sum(1 for r in results if r['success'])
            print(f"\n📊 Processing Summary:")
            print(f"   Total frames: {len(results)}")
            print(f"   Successful: {successful}")
            print(f"   Failed: {len(results) - successful}")
            
            # Save batch results
            results_file = Path(output_dir) / f"segmentation_batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            results_file.parent.mkdir(parents=True, exist_ok=True)
            with open(results_file, 'w') as f:
                json.dump(results, f, indent=2)
            print(f"📄 Batch results saved: {results_file}")
            
        else:
            # Process latest frame (default behavior)
            latest_frame = get_latest_frame(frames_dir)
            if not latest_frame:
                print("❌ No frames found to process")
                return 1
            
            print(f"🖼️  Processing latest frame: {latest_frame.name}")
            result = process_frame_segmentation(latest_frame, ec2_url, api_key, output_dir)
            
            if result['success']:
                print("✅ Segmentation completed successfully!")
                print(f"📁 Cutouts directory: {result['cutouts_directory']}")
                print(f"👕 Found {result['num_cutouts']} clothing items")
            else:
                print(f"❌ Segmentation failed: {result['error']}")
                return 1
        
        return 0
        
    except KeyboardInterrupt:
        print("\n⏹️  Process interrupted by user")
        return 1
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())