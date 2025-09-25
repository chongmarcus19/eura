#!/usr/bin/env python3
"""
Mira Fashion Analysis Script
Called by C++ camera module to analyze captured frames using OpenAI Vision API
"""

import os
import sys
import json
import base64
import requests
from pathlib import Path
import glob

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

def get_clothing_cutouts():
    """Find clothing cutouts from the most recent segmentation"""
    try:
        # Get cutouts directory from environment variable or use default
        cutouts_dir_env = os.getenv('CLOTHING_CUTOUTS_DIR')
        if cutouts_dir_env:
            cutouts_dir = Path(cutouts_dir_env)
        else:
            # Fallback to default location
            clothing_output_dir = os.getenv('CLOTHING_OUTPUT_DIR', 'clothing_analysis')
            cutouts_dir = Path(clothing_output_dir) / "cutouts"
        
        print(f"Looking for clothing cutouts in: {cutouts_dir}")
        
        if not cutouts_dir.exists():
            print(f"Clothing cutouts directory not found: {cutouts_dir}")
            return []
        
        # Find all clothing cutout files (PNG with transparency or JPG with white background)
        cutout_files = []
        cutout_files.extend(cutouts_dir.glob("*.png"))
        cutout_files.extend(cutouts_dir.glob("*.jpg"))
        cutout_files.extend(cutouts_dir.glob("*.jpeg"))
        
        if not cutout_files:
            print(f"No clothing cutouts found in {cutouts_dir}")
            return []
        
        # Sort by modification time (most recent first) and filename
        cutout_files.sort(key=lambda x: (x.stat().st_mtime, x.name), reverse=True)
        
        print(f"Found {len(cutout_files)} clothing cutouts")
        for cutout in cutout_files[:5]:  # Show first 5
            print(f"  - {cutout.name}")
        
        return cutout_files
    
    except Exception as e:
        print(f"Error finding clothing cutouts: {e}", file=sys.stderr)
        return []

def get_latest_session_frames(frames_dir="frames"):
    """Find all frames from the most recent session (fallback if no cutouts available)"""
    try:
        frame_files = list(Path(frames_dir).glob("session_*.jpg"))
        if not frame_files:
            return []
        
        # Group by session ID (extract from filename)
        sessions = {}
        for frame_file in frame_files:
            # Extract session ID from filename like: session_20250922_205741_758_frame_0001_front_20250922_205741_890.jpg
            parts = frame_file.name.split('_')
            if len(parts) >= 4:
                session_id = f"{parts[1]}_{parts[2]}_{parts[3]}"  # 20250922_205741_758
                if session_id not in sessions:
                    sessions[session_id] = []
                sessions[session_id].append(frame_file)
        
        # Get the most recent session (latest session ID)
        if not sessions:
            return []
        
        latest_session = max(sessions.keys())
        return sorted(sessions[latest_session])
    
    except Exception as e:
        print(f"Error finding frames: {e}", file=sys.stderr)
        return []

def select_best_clothing_items(cutout_files):
    """Select the best clothing cutouts for analysis"""
    if not cutout_files:
        return []
    
    # Prefer clothing items that are likely to be complete outfits
    # Look for files with 'shirt', 'top', 'dress' in the name first
    priority_items = []
    other_items = []
    
    for cutout in cutout_files:
        name_lower = cutout.name.lower()
        if any(keyword in name_lower for keyword in ['shirt', 'top', 'dress', 'jacket', 'sweater']):
            priority_items.append(cutout)
        else:
            other_items.append(cutout)
    
    # Return top priority items first, then others, limited to 3 items for analysis
    selected = (priority_items + other_items)[:3]
    return selected

def select_best_frame(frame_files):
    """Select the middle frame from the session as it's likely to be the most stable"""
    if not frame_files:
        return None
    
    # Take the middle frame
    middle_index = len(frame_files) // 2
    return frame_files[middle_index]

def encode_image_to_base64(image_path):
    """Encode image to base64 for OpenAI API"""
    try:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode('utf-8')
    except Exception as e:
        print(f"Error encoding image: {e}", file=sys.stderr)
        return None

def analyze_clothing_items_with_openai(clothing_items):
    """Send clothing cutouts to OpenAI for fashion analysis"""
    # Get API key from environment
    api_key = os.getenv('OPENAI_API_KEY')
    if not api_key:
        return "Error: OPENAI_API_KEY not found in environment variables"
    
    # Prepare images for the request
    image_contents = []
    for i, item_path in enumerate(clothing_items, 1):
        base64_image = encode_image_to_base64(item_path)
        if base64_image:
            # Determine image format
            file_ext = item_path.suffix.lower()
            mime_type = "image/png" if file_ext == ".png" else "image/jpeg"
            
            image_contents.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:{mime_type};base64,{base64_image}"
                }
            })
    
    if not image_contents:
        return "Error: Could not encode any clothing images"
    
    # Prepare OpenAI request
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }
    
    # Create content with text and all images
    content = [
        {
            "type": "text",
            "text": f"Please analyze these {len(image_contents)} clothing items from my outfit. These are individual clothing pieces extracted from a photo using AI. Provide brief fashion feedback considering color combinations, style coordination, and any suggestions for improvement. Be warm, encouraging, and focus on enhancing my personal style. Keep it concise but helpful, as if you're my friendly personal stylist."
        }
    ]
    content.extend(image_contents)
    
    payload = {
        "model": "gpt-4o",
        "messages": [
            {
                "role": "system",
                "content": "You are Mira, a professional fashion stylist with expertise in color theory, current trends, and personal styling. You're analyzing individual clothing pieces that have been extracted from photos using AI segmentation. Provide brief, encouraging feedback on the clothing items with specific, actionable suggestions. Be warm, supportive, and focus on enhancing the person's natural style. Keep responses concise but helpful."
            },
            {
                "role": "user",
                "content": content
            }
        ],
        "max_tokens": 250
    }
    
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30
        )
        
        if response.status_code == 200:
            result = response.json()
            return result["choices"][0]["message"]["content"]
        else:
            return f"OpenAI API Error: {response.status_code} - {response.text[:200]}"
            
    except Exception as e:
        return f"Request error: {str(e)}"

def analyze_outfit_with_openai(image_path):
    """Send single image to OpenAI for fashion analysis (fallback method)"""
    # Get API key from environment
    api_key = os.getenv('OPENAI_API_KEY')
    if not api_key:
        return "Error: OPENAI_API_KEY not found in environment variables"
    
    # Encode image
    base64_image = encode_image_to_base64(image_path)
    if not base64_image:
        return "Error: Could not encode image"
    
    # Prepare OpenAI request
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }
    
    payload = {
        "model": "gpt-4o",
        "messages": [
            {
                "role": "system",
                "content": "You are Mira, a professional fashion stylist with expertise in color theory, current trends, and personal styling. Provide brief, encouraging feedback on outfits with specific, actionable suggestions. Be warm, supportive, and focus on enhancing the person's natural style. Keep responses concise but helpful."
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Please analyze this outfit and provide brief fashion feedback. Consider color combinations, fit, styling, and any suggestions for improvement. Keep it concise but helpful, as if you're a friendly personal stylist."
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{base64_image}"
                        }
                    }
                ]
            }
        ],
        "max_tokens": 200
    }
    
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30
        )
        
        if response.status_code == 200:
            result = response.json()
            return result["choices"][0]["message"]["content"]
        else:
            return f"OpenAI API Error: {response.status_code} - {response.text[:200]}"
            
    except Exception as e:
        return f"Request error: {str(e)}"

def main():
    """Main function called by C++ camera module"""
    print("🎨 Mira's Fashion Analysis")
    print("=" * 40)
    
    # Load environment variables
    load_env_file()
    
    # First, try to find clothing cutouts from segmentation
    clothing_cutouts = get_clothing_cutouts()
    
    if clothing_cutouts:
        print("📸 Using clothing cutouts from segmentation analysis")
        
        # Select the best clothing items for analysis
        selected_items = select_best_clothing_items(clothing_cutouts)
        
        if not selected_items:
            print("Could not select clothing items for analysis.")
            return 1
        
        print(f"Selected {len(selected_items)} clothing items for analysis:")
        for item in selected_items:
            print(f"  - {item.name}")
        
        # Analyze clothing cutouts with OpenAI
        print("\nSending clothing items to Mira for fashion analysis...")
        analysis = analyze_clothing_items_with_openai(selected_items)
        
    else:
        print("📸 No clothing cutouts found, falling back to original frames")
        
        # Fallback: Find frames from the latest session
        frames = get_latest_session_frames()
        
        if not frames:
            print("No frame files found for analysis.")
            return 1
        
        print(f"Found {len(frames)} frames from latest session")
        
        # Select the best frame for analysis
        selected_frame = select_best_frame(frames)
        if not selected_frame:
            print("Could not select a frame for analysis.")
            return 1
        
        print(f"Selected frame: {selected_frame.name}")
        
        # Analyze with OpenAI
        print("Sending to Mira for fashion analysis...")
        analysis = analyze_outfit_with_openai(selected_frame)
    
    # Output Mira's response
    print("\n✨ Mira says:")
    print(f'"{analysis}"')
    
    return 0

if __name__ == "__main__":
    exit_code = main()
    sys.exit(exit_code)