#!/usr/bin/env python3
"""
OpenAI Semantic Analysis for Clothing Items
============================================
Uses OpenAI Vision API to generate semantic descriptions of clothing items.
Generates structured text semantics including:
- Type of clothing
- Color(s)
- Material or texture
- Pattern
- Style or feel
"""

import os
import base64
from pathlib import Path
from openai import OpenAI
import json

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv('/home/ubuntu/.env')
except ImportError:
    print("⚠️  python-dotenv not installed. Install with: pip install python-dotenv")
    pass

def encode_image(image_path):
    """Encode image to base64 for OpenAI API"""
    with open(image_path, "rb") as image_file:
        return base64.b64encode(image_file.read()).decode('utf-8')

def analyze_clothing_with_openai(image_path, api_key=None):
    """
    Analyze clothing item using OpenAI Vision API
    
    Args:
        image_path: Path to clothing item image
        api_key: OpenAI API key (optional, will use env var if not provided)
    
    Returns:
        dict: Semantic analysis results with structured descriptions
    """
    
    # Get API key from environment if not provided
    if api_key is None:
        api_key = os.getenv('OPENAI_API_KEY')
        if not api_key:
            raise ValueError("OpenAI API key not provided and OPENAI_API_KEY env var not set")
    
    # Initialize OpenAI client
    client = OpenAI(api_key=api_key)
    
    # Encode image
    base64_image = encode_image(image_path)
    
    # Create prompt for structured semantic analysis
    prompt = """Analyze this clothing item and provide EXACTLY 10 semantic descriptors (no more, no less) in the following categories:

1. Type of clothing (e.g., sweater, pants, t-shirt, jacket)
2. Primary color
3. Secondary color (if applicable, otherwise write "none")
4. Material or texture (e.g., cotton, fleece, silk, denim)
5. Pattern (e.g., striped, checked, plain, floral)
6. Fit style (e.g., slim, loose, relaxed, oversized)
7. Style category (e.g., casual, formal, athletic, vintage)
8. Feel or mood (e.g., cozy, professional, summer-ready, edgy)
9. Design detail (e.g., button-up, zip-front, pullover, plain)
10. Occasion suitability (e.g., everyday, office, outdoor, lounge)

Respond with ONLY a JSON object with these exact keys: "type", "primary_color", "secondary_color", "material", "pattern", "fit", "style", "feel", "design_detail", "occasion". No additional text or explanation."""

    try:
        # Make API request
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": prompt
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
            max_tokens=300
        )
        
        # Parse response
        content = response.choices[0].message.content
        
        # Strip markdown code block if present
        if content.startswith("```json"):
            content = content.replace("```json", "").replace("```", "").strip()
        elif content.startswith("```"):
            content = content.replace("```", "").strip()
        
        # Try to parse JSON response
        try:
            semantics = json.loads(content)
        except json.JSONDecodeError:
            # If not valid JSON, extract from text
            print(f"⚠️  Response not valid JSON after cleanup, parsing text: {content}")
            semantics = {
                "type": "unknown",
                "primary_color": "unknown",
                "secondary_color": "none",
                "material": "unknown",
                "pattern": "unknown",
                "fit": "unknown",
                "style": "unknown",
                "feel": "unknown",
                "design_detail": "unknown",
                "occasion": "unknown"
            }
        
        # Create natural language description (for text embedding)
        description_parts = []
        if semantics.get('primary_color'):
            description_parts.append(semantics['primary_color'])
        if semantics.get('secondary_color') and semantics['secondary_color'].lower() != 'none':
            description_parts.append(f"and {semantics['secondary_color']}")
        if semantics.get('pattern'):
            description_parts.append(semantics['pattern'])
        if semantics.get('material'):
            description_parts.append(semantics['material'])
        if semantics.get('type'):
            description_parts.append(semantics['type'])
        if semantics.get('fit'):
            description_parts.append(f"with {semantics['fit']} fit")
        if semantics.get('style'):
            description_parts.append(f"{semantics['style']} style")
        if semantics.get('feel'):
            description_parts.append(f"{semantics['feel']} feel")
        if semantics.get('design_detail'):
            description_parts.append(semantics['design_detail'])
        if semantics.get('occasion'):
            description_parts.append(f"for {semantics['occasion']}")
        
        natural_description = " ".join(description_parts)
        
        return {
            'success': True,
            'image_path': image_path,
            'semantics': semantics,
            'description': natural_description,
            'semantic_count': len([v for v in semantics.values() if v and v.lower() != 'none' and v.lower() != 'unknown']),
            'raw_response': content
        }
        
    except Exception as e:
        return {
            'success': False,
            'error': str(e),
            'image_path': image_path
        }

def analyze_clothing_batch(image_paths, api_key=None):
    """
    Analyze multiple clothing items
    
    Args:
        image_paths: List of image paths
        api_key: OpenAI API key
    
    Returns:
        list: Results for each image
    """
    results = []
    for image_path in image_paths:
        print(f"🔍 Analyzing: {Path(image_path).name}")
        result = analyze_clothing_with_openai(image_path, api_key)
        if result['success']:
            print(f"   ✅ Generated {result['semantic_count']} semantics")
            print(f"   📝 {result['description']}")
        else:
            print(f"   ❌ Failed: {result['error']}")
        results.append(result)
    return results

def main():
    """Test function"""
    import sys
    
    if len(sys.argv) > 1:
        image_path = sys.argv[1]
    else:
        print("Usage: python openai_semantic_analysis.py <image_path>")
        sys.exit(1)
    
    print("🤖 OpenAI Semantic Analysis")
    print("=" * 60)
    
    result = analyze_clothing_with_openai(image_path)
    
    if result['success']:
        print("\n✅ Analysis successful!")
        print(f"\n📝 Semantic Descriptors:")
        for key, value in result['semantics'].items():
            print(f"   {key}: {value}")
        print(f"\n💬 Natural Description:")
        print(f"   {result['description']}")
    else:
        print(f"\n❌ Analysis failed: {result['error']}")

if __name__ == "__main__":
    main()
