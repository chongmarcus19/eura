#!/usr/bin/env python3
"""
Mira EC2 Segmentation Client
Send images to the segmentation API server for processing.
"""

import requests
import json
import sys
from pathlib import Path
import argparse
import time

def send_image_for_segmentation(image_path, server_url="http://localhost:5000", 
                               output_format="json", confidence=0.5):
    """
    Send an image to the segmentation API server.
    
    Args:
        image_path: Path to the image file
        server_url: URL of the API server
        output_format: 'json' for JSON response, 'image' for image response
        confidence: Confidence threshold for segmentation
    
    Returns:
        Response data (dict for JSON, bytes for image)
    """
    
    # Check if image exists
    if not Path(image_path).exists():
        raise FileNotFoundError(f"Image file not found: {image_path}")
    
    # Prepare the request
    try:
        with open(image_path, 'rb') as image_file:
            files = {'image': image_file}
            data = {
                'format': output_format,
                'confidence': str(confidence)
            }
            
            print(f"📤 Sending {image_path} to {server_url}")
            print(f"   Format: {output_format}, Confidence: {confidence}")
            
            start_time = time.time()
            response = requests.post(
                f"{server_url}/segment",
                files=files,
                data=data,
                timeout=180  # 3 minutes
            )
            end_time = time.time()
            
            print(f"⏱️  Processing time: {end_time - start_time:.2f} seconds")
            
            if response.status_code == 200:
                print("✅ Segmentation successful!")
                
                if output_format == "json":
                    return response.json()
                else:
                    return response.content
            else:
                print(f"❌ Error: {response.status_code}")
                try:
                    error_data = response.json()
                    print(f"   {error_data.get('error', 'Unknown error')}")
                except:
                    print(f"   {response.text[:200]}")
                return None
                
    except requests.exceptions.Timeout:
        print("⏰ Request timed out")
        return None
    except Exception as e:
        print(f"❌ Error: {e}")
        return None

def main():
    """Main function"""
    parser = argparse.ArgumentParser(description="Send image to Mira segmentation API")
    parser.add_argument("image_path", help="Path to the image file")
    parser.add_argument("--server", default="http://localhost:5000", 
                       help="API server URL (default: http://localhost:5000)")
    parser.add_argument("--format", choices=["json", "image"], default="json",
                       help="Output format: json or image (default: json)")
    parser.add_argument("--confidence", type=float, default=0.5,
                       help="Confidence threshold (default: 0.5)")
    parser.add_argument("--output", help="Output file path (optional)")
    
    args = parser.parse_args()
    
    # Test health check first
    try:
        health_response = requests.get(f"{args.server}/health", timeout=5)
        if health_response.status_code == 200:
            print(f"🟢 Server is healthy: {args.server}")
        else:
            print(f"🟡 Server responded with status: {health_response.status_code}")
    except:
        print(f"🔴 Server not reachable: {args.server}")
        return 1
    
    # Send image for segmentation
    result = send_image_for_segmentation(
        args.image_path, 
        args.server, 
        args.format, 
        args.confidence
    )
    
    if result is None:
        return 1
    
    # Handle output
    input_path = Path(args.image_path)
    
    if args.format == "json":
        # Save JSON result
        if args.output:
            output_file = args.output
        else:
            output_file = f"{input_path.stem}_segmentation_result.json"
        
        with open(output_file, 'w') as f:
            json.dump(result, f, indent=2)
        
        print(f"💾 JSON result saved: {output_file}")
        
        # Print summary
        if result.get('success'):
            print(f"📊 Summary:")
            print(f"   Input: {result.get('input_filename')}")
            print(f"   Timestamp: {result.get('timestamp')}")
            if 'results' in result:
                results = result['results']
                print(f"   Person cutout: {results.get('person_cutout', 'N/A')}")
                print(f"   Results folder: {results.get('segmentation_results', 'N/A')}")
    
    else:  # image format
        # Save image result
        if args.output:
            output_file = args.output
        else:
            output_file = f"{input_path.stem}_segmented.jpg"
        
        with open(output_file, 'wb') as f:
            f.write(result)
        
        print(f"🖼️  Segmented image saved: {output_file}")
        print(f"   Size: {len(result)} bytes")
    
    return 0

if __name__ == "__main__":
    sys.exit(main())