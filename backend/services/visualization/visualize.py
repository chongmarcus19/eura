"""
Outfit Visualization Service
Generates outfit previews by compositing garments onto mannequins using AI (Gemini)
"""

import os
import base64
import logging
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dotenv import load_dotenv

# Load environment variables
env_path = Path(__file__).parent.parent.parent / '.env'
load_dotenv(env_path)

try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    print("⚠️  Google Generative AI library not available. Install with: pip install google-generativeai")

try:
    from PIL import Image
    import io
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

logger = logging.getLogger(__name__)

# Paths
VISUALIZATION_DIR = Path(__file__).parent
MANNEQUINS_DIR = VISUALIZATION_DIR / "mannequins"
OUTPUTS_DIR = VISUALIZATION_DIR / "outputs"
PROMPTS_DIR = Path(__file__).parent.parent.parent / "methods" / "prompts"

# Gemini client cache
_gemini_configured = False


def _ensure_gemini_configured():
    """Configure Gemini API if not already done"""
    global _gemini_configured
    if not _gemini_configured:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not found in environment")
        genai.configure(api_key=api_key)
        _gemini_configured = True


def load_prompt(prompt_name: str) -> str:
    """Load a prompt from the prompts directory"""
    prompt_path = PROMPTS_DIR / f"{prompt_name}.txt"
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt not found: {prompt_path}")
    return prompt_path.read_text()


def get_mannequin_path(gender: str = "male", body_type: str = None) -> Path:
    """Get path to mannequin image"""
    mannequin_dir = MANNEQUINS_DIR / gender
    if not mannequin_dir.exists():
        raise FileNotFoundError(f"Mannequin directory not found: {mannequin_dir}")
    if body_type:
        return mannequin_dir / f"{body_type}.png"
    # If no body type specified, get first available mannequin
    for f in mannequin_dir.iterdir():
        if f.suffix.lower() in ['.png', '.jpg', '.jpeg']:
            return f
    raise FileNotFoundError(f"No mannequin found in {mannequin_dir}")


def load_image_as_base64(image_path: Path) -> str:
    """Load image and convert to base64"""
    with open(image_path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def base64_to_pil(base64_string: str) -> "Image.Image":
    """Convert base64 string to PIL Image"""
    # Remove data URL prefix if present
    if "," in base64_string:
        base64_string = base64_string.split(",")[1]
    image_data = base64.b64decode(base64_string)
    return Image.open(io.BytesIO(image_data))


def visualize_outfit(
    garment_images: List[Dict[str, str]],
    mannequin_gender: str = "male",
    mannequin_body_type: str = None
) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Generate outfit visualization by dressing a mannequin with provided garments.
    
    Args:
        garment_images: List of dicts with 'image' (base64) and 'category' keys
                       e.g., [{"image": "base64...", "category": "top"}, ...]
        mannequin_gender: "male" or "female"
        mannequin_body_type: Optional body type (e.g., "athletic", "average")
    
    Returns:
        Tuple of (image_bytes, error_message)
        - On success: (bytes, None)
        - On failure: (None, error_string)
    """
    if not GEMINI_AVAILABLE:
        return None, "Gemini library not available"
    
    if not PIL_AVAILABLE:
        return None, "PIL library not available"
    
    if not garment_images:
        return None, "No garment images provided"
    
    try:
        _ensure_gemini_configured()
        
        # Get mannequin
        mannequin_path = get_mannequin_path(mannequin_gender, mannequin_body_type)
        mannequin_img = Image.open(mannequin_path)
        logger.info(f"Loaded mannequin: {mannequin_path.name}")
        
        # Load prompt
        try:
            prompt = load_prompt("visualize_outfit")
        except FileNotFoundError:
            prompt = "Generate an image of this outfit on the mannequin. Preserve exact colors and textures."
        
        # Build content for Gemini
        content = [prompt, "IMAGE 1 - MANNEQUIN (dress this figure with the clothing):", mannequin_img]
        
        # Add each garment
        for i, garment in enumerate(garment_images):
            garment_img = base64_to_pil(garment["image"])
            category = garment.get("category", "garment").replace("_", " ")
            content.append(f"IMAGE {i+2} - {category.upper()} (preserve exact appearance):")
            content.append(garment_img)
        
        content.append("Generate the visualization image now.")
        
        # Call Gemini
        model = genai.GenerativeModel(
            'gemini-2.0-flash-exp-image-generation',
            generation_config={
                "temperature": 0.3,
                "response_modalities": ["TEXT", "IMAGE"],
            }
        )
        
        logger.info(f"Sending {len(garment_images)} garments to Gemini for visualization")
        response = model.generate_content(content)
        
        # Extract generated image
        if response.candidates:
            for candidate in response.candidates:
                if hasattr(candidate, 'content') and candidate.content.parts:
                    for part in candidate.content.parts:
                        if hasattr(part, 'inline_data') and part.inline_data:
                            image_data = part.inline_data.data
                            if isinstance(image_data, str):
                                image_data = base64.b64decode(image_data)
                            logger.info(f"Generated visualization: {len(image_data)} bytes")
                            return image_data, None
        
        return None, "Gemini did not return an image"
        
    except FileNotFoundError as e:
        logger.error(f"File not found: {e}")
        return None, str(e)
    except Exception as e:
        logger.error(f"Visualization error: {e}")
        return None, str(e)


def test_visualization():
    """
    Test the core visualization concept:
    - Load mannequin + garment cutouts
    - Send to Gemini with a prompt
    - Save the result
    """
    if not GEMINI_AVAILABLE:
        print("❌ Please install google-generativeai: pip install google-generativeai")
        return
    
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("❌ GEMINI_API_KEY not found in environment")
        return
    
    # Configure Gemini
    genai.configure(api_key=api_key)
    
    # Paths to test images
    mannequin_path = MANNEQUINS_DIR / "male" / "Gemini_Generated_Image_n7sygin7sygin7sy.png"
    cutouts_dir = Path(__file__).parent.parent.parent / "legacy" / "clothing_segmentation_results" / "individual_items"
    top_path = cutouts_dir / "clothing_item_04_upper_clothes.jpg"
    pants_path = cutouts_dir / "clothing_item_06_pants.jpg"
    
    # Verify files exist
    for path, name in [(mannequin_path, "Mannequin"), (top_path, "Top"), (pants_path, "Pants")]:
        if not path.exists():
            print(f"❌ {name} not found: {path}")
            return
        print(f"✅ {name}: {path.name}")
    
    # Load images
    print("\n📸 Loading images...")
    mannequin_data = load_image_as_base64(mannequin_path)
    top_data = load_image_as_base64(top_path)
    pants_data = load_image_as_base64(pants_path)
    
    # Load prompt from file
    try:
        prompt = load_prompt("visualize_outfit")
        print("✅ Loaded prompt from visualize_outfit.txt")
    except FileNotFoundError as e:
        print(f"⚠️  {e}, using default prompt")
        prompt = "Generate an image of this outfit on the mannequin. Preserve exact colors and textures."

    print("\n🤖 Sending to Gemini...")
    print(f"   Prompt: {prompt[:100]}...")
    
    try:
        # Use Gemini 2.0 Flash Image Generation with image output modality
        model = genai.GenerativeModel(
            'gemini-2.0-flash-exp-image-generation',
            generation_config={
                "temperature": 0.3,  # Lower for more consistency
                "response_modalities": ["TEXT", "IMAGE"],
            }
        )
        
        from PIL import Image
        import io
        
        # Load images as PIL for Gemini
        mannequin_img = Image.open(mannequin_path)
        top_img = Image.open(top_path)
        pants_img = Image.open(pants_path)
        
        # Build content with clear labels for each image
        response = model.generate_content(
            [
                prompt,
                "IMAGE 1 - MANNEQUIN (dress this figure with the clothing):",
                mannequin_img,
                "IMAGE 2 - TOP GARMENT (place on upper body, preserve exact appearance):",
                top_img,
                "IMAGE 3 - PANTS/BOTTOMS (place on lower body, preserve exact appearance):",
                pants_img,
                "Generate the visualization image now."
            ]
        )
        
        print("\n📝 Gemini Response:")
        print("-" * 50)
        
        # Debug: print full response structure
        print(f"Response candidates: {len(response.candidates) if response.candidates else 0}")
        if response.candidates:
            for i, candidate in enumerate(response.candidates):
                print(f"Candidate {i}: finish_reason={candidate.finish_reason}")
                if hasattr(candidate, 'content') and candidate.content:
                    print(f"  Parts: {len(candidate.content.parts)}")
                    for j, part in enumerate(candidate.content.parts):
                        print(f"    Part {j}: {type(part).__name__}")
                        if hasattr(part, 'text') and part.text:
                            print(f"      Text: {part.text[:200]}...")
                        if hasattr(part, 'inline_data') and part.inline_data:
                            print(f"      Image data: {part.inline_data.mime_type}, {len(part.inline_data.data)} bytes")
        
        try:
            if response.text:
                print(f"\nText response: {response.text}")
        except ValueError:
            print("\nNo text in response")
        
        print("-" * 50)
        
        # Check if there's a generated image in the response
        if hasattr(response, 'candidates') and response.candidates:
            for candidate in response.candidates:
                if hasattr(candidate, 'content') and candidate.content.parts:
                    for part in candidate.content.parts:
                        if hasattr(part, 'inline_data') and part.inline_data:
                            # Save the generated image
                            output_path = OUTPUTS_DIR / "test_visualization_result.png"
                            image_data = part.inline_data.data
                            
                            # Check if it's bytes or base64 string
                            if isinstance(image_data, str):
                                image_data = base64.b64decode(image_data)
                            
                            print(f"\n   Image data size: {len(image_data)} bytes")
                            
                            with open(output_path, "wb") as f:
                                f.write(image_data)
                            print(f"✅ Generated image saved to: {output_path}")
                            return output_path
        
        print("\n⚠️  No image was generated. Gemini returned text only.")
        print("   This model may not support image generation, or the request needs adjustment.")
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    print("=" * 60)
    print("🎨 Outfit Visualization Test")
    print("=" * 60)
    test_visualization()
