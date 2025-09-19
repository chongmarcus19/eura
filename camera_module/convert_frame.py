#!/usr/bin/env python3
"""
Frame conversion script - converts raw frame data to JPEG/PNG
Called from C++ code to handle image saving with codecs
"""

import sys
import numpy as np
from PIL import Image

def save_frame_as_jpeg(width, height, bgr_data, output_path):
    """Convert raw BGR data to JPEG and save"""
    try:
        # Reshape raw data into numpy array (BGR format from OpenCV)
        frame_array = np.frombuffer(bgr_data, dtype=np.uint8)
        frame_bgr = frame_array.reshape(height, width, 3)
        
        # Convert BGR to RGB for PIL
        frame_rgb = frame_bgr[:, :, ::-1]  # Reverse channel order
        
        # Create PIL image and save as JPEG
        img = Image.fromarray(frame_rgb)
        img.save(output_path, 'JPEG', quality=90)
        return True
    except Exception as e:
        print(f"Error saving JPEG: {e}", file=sys.stderr)
        return False

def save_frame_as_png(width, height, bgr_data, output_path):
    """Convert raw BGR data to PNG and save"""
    try:
        # Reshape raw data into numpy array (BGR format from OpenCV)
        frame_array = np.frombuffer(bgr_data, dtype=np.uint8)
        frame_bgr = frame_array.reshape(height, width, 3)
        
        # Convert BGR to RGB for PIL
        frame_rgb = frame_bgr[:, :, ::-1]  # Reverse channel order
        
        # Create PIL image and save as PNG
        img = Image.fromarray(frame_rgb)
        img.save(output_path, 'PNG', optimize=True)
        return True
    except Exception as e:
        print(f"Error saving PNG: {e}", file=sys.stderr)
        return False

if __name__ == "__main__":
    if len(sys.argv) != 5:
        print("Usage: python convert_frame.py <width> <height> <format> <output_path>")
        print("Reads raw BGR data from stdin")
        sys.exit(1)
    
    width = int(sys.argv[1])
    height = int(sys.argv[2])
    format_type = sys.argv[3].lower()
    output_path = sys.argv[4]
    
    # Read raw BGR data from stdin
    bgr_data = sys.stdin.buffer.read()
    
    if format_type == "jpeg" or format_type == "jpg":
        success = save_frame_as_jpeg(width, height, bgr_data, output_path)
    elif format_type == "png":
        success = save_frame_as_png(width, height, bgr_data, output_path)
    else:
        print(f"Unsupported format: {format_type}", file=sys.stderr)
        sys.exit(1)
    
    sys.exit(0 if success else 1)