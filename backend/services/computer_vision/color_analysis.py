"""
Color Analysis Utilities
Analyzes clothing item colors for tone, brightness, and compatibility
"""

import io
from typing import Dict
from PIL import Image


def get_color_tone(image_data: bytes) -> str:
    """
    Determine if an item is warm, cool, or neutral toned based on RGB analysis.
    
    Args:
        image_data: Raw image bytes
        
    Returns:
        'warm', 'cool', or 'neutral'
    
    Algorithm:
        - Warm tones: Red > Blue (reds, oranges, yellows, browns)
        - Cool tones: Blue > Red (blues, purples, greens)
        - Neutral: Similar red and blue values (greys, blacks, whites, beiges)
    """
    try:
        # Load image
        img = Image.open(io.BytesIO(image_data)).convert('RGB')
        
        # Resize for faster processing
        img_small = img.resize((50, 50))
        pixels = list(img_small.getdata())
        
        # Calculate average RGB values
        avg_r = sum(p[0] for p in pixels) / len(pixels)
        avg_g = sum(p[1] for p in pixels) / len(pixels)
        avg_b = sum(p[2] for p in pixels) / len(pixels)
        
        # Determine tone based on red-blue balance
        threshold = 15  # Minimum difference to classify as warm/cool
        
        if avg_r > avg_b + threshold:
            return 'warm'
        elif avg_b > avg_r + threshold:
            return 'cool'
        else:
            return 'neutral'
            
    except Exception as e:
        # Default to neutral on error
        print(f"Warning: Color tone extraction failed: {e}")
        return 'neutral'


def tones_compatible(tone1: str, tone2: str) -> bool:
    """
    Check if two color tones are compatible for outfit pairing.
    
    Args:
        tone1: First item's tone ('warm', 'cool', or 'neutral')
        tone2: Second item's tone ('warm', 'cool', or 'neutral')
        
    Returns:
        True if tones work well together
        
    Compatibility Rules:
        - Same tone = Compatible (warm + warm, cool + cool)
        - Neutral + anything = Compatible (neutral is versatile)
        - Warm + cool = Not compatible (clashing)
    """
    # Same tone is always compatible
    if tone1 == tone2:
        return True
    
    # Neutral goes with everything
    if 'neutral' in [tone1, tone2]:
        return True
    
    # Warm + cool = clash
    return False


def get_color_analysis(image_data: bytes) -> Dict:
    """
    Get comprehensive color analysis of an item.
    
    Args:
        image_data: Raw image bytes
        
    Returns:
        {
            'tone': str,
            'avg_rgb': tuple,
            'brightness': float (0-1)
        }
    """
    try:
        img = Image.open(io.BytesIO(image_data)).convert('RGB')
        img_small = img.resize((50, 50))
        pixels = list(img_small.getdata())
        
        # Calculate averages
        avg_r = sum(p[0] for p in pixels) / len(pixels)
        avg_g = sum(p[1] for p in pixels) / len(pixels)
        avg_b = sum(p[2] for p in pixels) / len(pixels)
        
        # Calculate brightness (0-1 scale)
        brightness = (avg_r + avg_g + avg_b) / (3 * 255)
        
        return {
            'tone': get_color_tone(image_data),
            'avg_rgb': (avg_r, avg_g, avg_b),
            'brightness': brightness
        }
        
    except Exception as e:
        print(f"Warning: Color analysis failed: {e}")
        return {
            'tone': 'neutral',
            'avg_rgb': (128, 128, 128),
            'brightness': 0.5
        }
