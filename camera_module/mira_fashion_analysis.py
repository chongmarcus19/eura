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

def get_latest_session_frames(frames_dir="../frames"):
    """Find all frames from the most recent session"""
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

def analyze_outfit_with_openai(image_path):
    """Send image to OpenAI for fashion analysis"""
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
    
    # Find frames from the latest session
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