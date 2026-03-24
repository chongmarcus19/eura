"""
OpenAI Client for Mira
Handles OpenAI API calls for fashion analysis and rating
"""

import os
import json
import asyncio
import base64
import logging
import time
import threading
from typing import List, Dict, Optional
from pathlib import Path

try:
    from openai import OpenAI, AsyncOpenAI, APITimeoutError, RateLimitError, APIConnectionError, InternalServerError
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    print("⚠️  OpenAI library not available. Install with: pip install openai")

# Retry configuration for transient OpenAI failures (429s, 500s, timeouts)
_MAX_RETRIES = 3
_BACKOFF_BASE = 1.0  # seconds: 1s, 2s, 4s
_REQUEST_TIMEOUT = 20.0  # hard timeout per API call

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Circuit breaker — fail fast during sustained OpenAI outages
# ---------------------------------------------------------------------------

class CircuitBreaker:
    """Simple circuit breaker: closed → open (after N failures) → half-open (after cooldown)."""

    def __init__(self, failure_threshold: int = 3, recovery_timeout: float = 30.0):
        self._failures = 0
        self._last_failure = 0.0
        self._state = "closed"  # closed | open | half-open
        self._probe_in_flight = False  # only one half-open probe at a time
        self._lock = threading.Lock()
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def can_execute(self) -> bool:
        with self._lock:
            if self._state == "closed":
                return True
            if self._state == "open":
                if time.time() - self._last_failure > self.recovery_timeout:
                    if self._probe_in_flight:
                        return False  # another probe is already testing recovery
                    self._state = "half-open"
                    self._probe_in_flight = True
                    return True
                return False
            # half-open with no probe in flight shouldn't happen, but allow it
            return not self._probe_in_flight

    def record_success(self):
        with self._lock:
            self._failures = 0
            self._state = "closed"
            self._probe_in_flight = False

    def record_failure(self):
        with self._lock:
            self._failures += 1
            self._last_failure = time.time()
            self._probe_in_flight = False
            if self._failures >= self.failure_threshold:
                if self._state != "open":
                    logger.warning(
                        f"Circuit breaker OPEN after {self._failures} consecutive failures "
                        f"(cooldown {self.recovery_timeout}s)"
                    )
                self._state = "open"


class CircuitOpenError(Exception):
    """Raised when the circuit breaker is open and rejecting calls."""
    pass


_openai_breaker = CircuitBreaker(failure_threshold=3, recovery_timeout=30)


async def async_call_with_retry(client, **kwargs):
    """Async retry wrapper for AsyncOpenAI chat.completions.create calls.

    Retries up to _MAX_RETRIES times with exponential backoff (1s, 2s, 4s)
    on rate-limit (429), server errors (500+), timeouts, and connection errors.
    Respects the global circuit breaker — fails fast during sustained outages.

    Args:
        client: An AsyncOpenAI instance.
        **kwargs: Forwarded to client.chat.completions.create().
    """
    from openai import APITimeoutError, RateLimitError, APIConnectionError, InternalServerError

    if not _openai_breaker.can_execute():
        raise CircuitOpenError(
            "OpenAI circuit breaker is open — failing fast. "
            f"Will retry after {_openai_breaker.recovery_timeout}s cooldown."
        )

    last_exc = None
    for attempt in range(_MAX_RETRIES):
        try:
            result = await client.chat.completions.create(**kwargs)
            _openai_breaker.record_success()
            return result
        except (RateLimitError, InternalServerError, APITimeoutError, APIConnectionError) as e:
            last_exc = e
            if attempt < _MAX_RETRIES - 1:
                wait = _BACKOFF_BASE * (2 ** attempt)
                logger.warning(
                    f"OpenAI async transient error (attempt {attempt + 1}/{_MAX_RETRIES}): "
                    f"{type(e).__name__}: {e} — retrying in {wait:.0f}s"
                )
                await asyncio.sleep(wait)
            else:
                logger.error(
                    f"OpenAI async failed after {_MAX_RETRIES} attempts: "
                    f"{type(e).__name__}: {e}"
                )
                _openai_breaker.record_failure()
    raise last_exc


class OpenAIClient:
    """Client for OpenAI Vision API calls"""
    
    def __init__(self, api_key: Optional[str] = None, model: str = "gpt-4o"):
        """
        Initialize OpenAI client
        
        Args:
            api_key: OpenAI API key (defaults to OPENAI_API_KEY env var)
            model: Model to use (default: gpt-4o for vision)
        """
        if not OPENAI_AVAILABLE:
            raise ImportError("OpenAI library required. Install with: pip install openai")
        
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        if not self.api_key:
            raise ValueError("OpenAI API key required. Set OPENAI_API_KEY environment variable.")
        
        self.model = model
        self.client = OpenAI(api_key=self.api_key, timeout=_REQUEST_TIMEOUT)
        self._async_client = None  # Lazy-initialized on first async call
        logger.info(f"OpenAI client initialized with model: {model}")

    @property
    def async_client(self):
        """Lazy-initialized AsyncOpenAI client. Only created when async methods are used."""
        if self._async_client is None:
            self._async_client = AsyncOpenAI(api_key=self.api_key, timeout=_REQUEST_TIMEOUT)
        return self._async_client

    def _call_with_retry(self, **kwargs) -> object:
        """Call chat.completions.create with retry on transient failures.

        Retries up to _MAX_RETRIES times with exponential backoff (1s, 2s, 4s)
        on rate-limit (429), server errors (500+), timeouts, and connection errors.
        Respects the global circuit breaker — fails fast during sustained outages.
        """
        if not _openai_breaker.can_execute():
            raise CircuitOpenError(
                "OpenAI circuit breaker is open — failing fast. "
                f"Will retry after {_openai_breaker.recovery_timeout}s cooldown."
            )

        last_exc = None
        for attempt in range(_MAX_RETRIES):
            try:
                result = self.client.chat.completions.create(**kwargs)
                _openai_breaker.record_success()
                return result
            except (RateLimitError, InternalServerError, APITimeoutError, APIConnectionError) as e:
                last_exc = e
                if attempt < _MAX_RETRIES - 1:
                    wait = _BACKOFF_BASE * (2 ** attempt)
                    logger.warning(
                        f"OpenAI transient error (attempt {attempt + 1}/{_MAX_RETRIES}): "
                        f"{type(e).__name__}: {e} — retrying in {wait:.0f}s"
                    )
                    time.sleep(wait)
                else:
                    logger.error(
                        f"OpenAI failed after {_MAX_RETRIES} attempts: "
                        f"{type(e).__name__}: {e}"
                    )
                    _openai_breaker.record_failure()
        raise last_exc
    
    def encode_image(self, image_data: bytes) -> str:
        """
        Encode image bytes to base64 string
        
        Args:
            image_data: Raw image bytes
            
        Returns:
            Base64 encoded string
        """
        return base64.b64encode(image_data).decode('utf-8')
    
    _DEFAULT_VISION_SYSTEM = (
        "You are Eura, a professional fashion stylist with a sharp eye. "
        "Your job is to analyze CLOTHING, ACCESSORIES, and STYLING visible in photos. "
        "Focus exclusively on garments, colors, textures, patterns, fit, and styling choices. "
        "Never describe or identify the person — only analyze what they are wearing."
    )

    _DEFAULT_FRAME_ITEM = {
        'base_type': 'clothing item',
        'display_name': 'clothing item',
        'color': 'unknown',
        'color_secondary': 'none',
        'style': 'casual',
        'season': 'all-season',
        'material': 'cotton',
        'description': 'Clothing item',
        'formality': 5,
        'vibes': ['versatile'],
        'seasonality': 'all-season'
    }

    _COMPREHENSIVE_PROMPT = """Analyze this image comprehensively and return ALL of the following in a single JSON response:

1. IMAGE_TYPE: How is the clothing presented?
   - "handheld": Being held up by someone (not being worn)
   - "worn": Being worn on a person's body
   - "laid_flat": Clothing item laid flat on a surface

2. ITEMS_DETECTED: For EACH visible clothing item, extract:
   - base_type: Specific type (hoodie, jeans, t-shirt, dress, sneakers, etc.)
   - display_name: Natural conversational name (e.g., "grey hoodie", "blue jeans")
   - color: Dominant color
   - color_secondary: Secondary color if any (or "none")
   - style: casual, formal, sporty, streetwear, minimalist
   - season: spring, summer, fall, winter, all-season
   - material: Best guess (cotton, denim, polyester, wool, leather)
   - description: Brief 1-sentence description
   - formality: Integer 1-10 (1=loungewear, 5=smart casual, 7=business casual, 10=formal)
   - vibes: List of 2-3 aesthetic words (e.g., ["edgy", "urban"], ["preppy", "classic"])
   - seasonality: "all-season", "summer", "winter", "spring/fall"

   NOTE: Do NOT determine category (top/pants/dress) - that comes from segmentation.

3. CLIPSEG_PROMPT (only if image_type is "handheld" or "laid_flat"):
   - Short 5-8 word prompt describing the item for segmentation
   - Example: "grey hoodie being held up"

Respond with ONLY valid JSON:
{
  "image_type": "worn" | "handheld" | "laid_flat",
  "items_detected": [
    {
      "base_type": "...",
      "display_name": "...",
      "color": "...",
      "color_secondary": "...",
      "style": "...",
      "season": "...",
      "material": "...",
      "description": "...",
      "formality": 5,
      "vibes": ["...", "..."],
      "seasonality": "..."
    }
  ],
  "clipseg_prompt": "..." or null,
  "item_count": 1
}"""

    def analyze_with_vision(
        self,
        prompt: str,
        images: List[bytes],
        max_tokens: int = 1000,
        temperature: float = 0.7,
        response_format: Optional[Dict] = None,
        system_message: Optional[str] = None,
        detail: str = "auto",
    ) -> Dict:
        """
        Call OpenAI Vision API with images and prompt

        Args:
            prompt: Text prompt for analysis
            images: List of image data (bytes)
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature (0-2)
            system_message: Custom system message. Falls back to default if None.

        Returns:
            Parsed JSON response from OpenAI
        """
        # Prepare image content
        image_content = []
        for img_data in images:
            base64_image = self.encode_image(img_data)
            image_content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{base64_image}",
                    "detail": detail,
                }
            })

        # Add system context + text prompt
        messages = [
            {
                "role": "system",
                "content": system_message if system_message is not None else self._DEFAULT_VISION_SYSTEM,
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    *image_content
                ]
            }
        ]
        
        try:
            logger.info(f"Calling OpenAI API with {len(images)} images")
            api_kwargs = dict(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature
            )
            if response_format:
                api_kwargs["response_format"] = response_format
            response = self._call_with_retry(**api_kwargs)
            
            # Extract response
            finish_reason = response.choices[0].finish_reason
            if finish_reason == "length":
                logger.warning("OpenAI response truncated (hit max_tokens limit)")
            content = response.choices[0].message.content

            if content is None:
                logger.warning("OpenAI returned None content (possibly truncated or refused)")
                return {"response": ""}

            # Try to parse as JSON (handle markdown code blocks)
            try:
                # Remove markdown code blocks if present
                cleaned_content = content.strip()
                if cleaned_content.startswith("```json"):
                    cleaned_content = cleaned_content.replace("```json", "").replace("```", "").strip()
                elif cleaned_content.startswith("```"):
                    cleaned_content = cleaned_content.replace("```", "").strip()
                
                result = json.loads(cleaned_content)
                logger.info("Successfully parsed JSON response")
                return result
            except json.JSONDecodeError:
                logger.warning("Response is not valid JSON, returning raw text")
                return {"response": content}
                
        except Exception as e:
            logger.error(f"OpenAI API call failed: {e}")
            raise
    
    def analyze_with_text(
        self,
        prompt: str,
        max_tokens: int = 500,
        temperature: float = 0.7,
        system_message: Optional[str] = None,
        model: Optional[str] = None,
        response_format: Optional[Dict] = None,
    ) -> Dict:
        """
        Call OpenAI API with text-only prompt (no images)

        Args:
            prompt: Text prompt (sent as user message)
            max_tokens: Maximum tokens in response
            temperature: Sampling temperature
            system_message: Optional system message prepended to the conversation.
            model: Optional model override (defaults to self.model).
            response_format: Optional response format (e.g. {"type": "json_object"}).

        Returns:
            Parsed JSON response
        """
        try:
            logger.info("Calling OpenAI API (text-only)")
            messages = []
            if system_message is not None:
                messages.append({"role": "system", "content": system_message})
            messages.append({"role": "user", "content": prompt})
            kwargs = dict(
                model=model or self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            if response_format:
                kwargs["response_format"] = response_format
            response = self._call_with_retry(**kwargs)

            finish_reason = response.choices[0].finish_reason
            if finish_reason == "length":
                logger.warning("OpenAI text response truncated (hit max_tokens limit)")

            content = response.choices[0].message.content

            try:
                result = json.loads(content)
                if isinstance(result, dict):
                    result['_finish_reason'] = finish_reason
                return result
            except json.JSONDecodeError:
                return {"response": content, "_finish_reason": finish_reason}
                
        except Exception as e:
            logger.error(f"OpenAI API call failed: {e}")
            raise
    
    def analyze_frame_comprehensive(
        self,
        image_data: bytes,
        include_clipseg_prompt: bool = True
    ) -> Dict:
        """
        BATCHED ANALYSIS: Single API call that returns multiple analyses.
        Replaces 2-3 separate calls with one comprehensive call.
        
        This method combines:
        - Image type classification (handheld/worn/laid_flat)
        - Item semantics extraction (category, color, style, formality, vibes)
        - CLIPSeg prompt generation (for handheld items)
        
        Args:
            image_data: Raw image bytes (JPEG/PNG)
            include_clipseg_prompt: Whether to generate CLIPSeg prompt (for handheld)
            
        Returns:
            {
                'image_type': 'handheld' | 'worn' | 'laid_flat',
                'items_detected': [
                    {
                        'base_type': str,
                        'base_category': str,
                        'display_name': str,
                        'color': str,
                        'style': str,
                        'season': str,
                        'material': str,
                        'description': str,
                        'formality': int (1-10),
                        'vibes': List[str],
                        'seasonality': str
                    }
                ],
                'clipseg_prompt': str (only if handheld and include_clipseg_prompt=True),
                'item_count': int
            }
        
        Cost savings: ~60-70% reduction vs separate calls
        """
        prompt = """Analyze this image comprehensively and return ALL of the following in a single JSON response:

1. IMAGE_TYPE: How is the clothing presented?
   - "handheld": Being held up by someone (not being worn)
   - "worn": Being worn on a person's body
   - "laid_flat": Clothing item laid flat on a surface

2. ITEMS_DETECTED: For EACH visible clothing item, extract:
   - base_type: Specific type (hoodie, jeans, t-shirt, dress, sneakers, etc.)
   - display_name: Natural conversational name (e.g., "grey hoodie", "blue jeans")
   - color: Dominant color
   - color_secondary: Secondary color if any (or "none")
   - style: casual, formal, sporty, streetwear, minimalist
   - season: spring, summer, fall, winter, all-season
   - material: Best guess (cotton, denim, polyester, wool, leather)
   - description: Brief 1-sentence description
   - formality: Integer 1-10 (1=loungewear, 5=smart casual, 7=business casual, 10=formal)
   - vibes: List of 2-3 aesthetic words (e.g., ["edgy", "urban"], ["preppy", "classic"])
   - seasonality: "all-season", "summer", "winter", "spring/fall"
   
   NOTE: Do NOT determine category (top/pants/dress) - that comes from segmentation.

3. CLIPSEG_PROMPT (only if image_type is "handheld" or "laid_flat"):
   - Short 5-8 word prompt describing the item for segmentation
   - Example: "grey hoodie being held up"

Respond with ONLY valid JSON:
{
  "image_type": "worn" | "handheld" | "laid_flat",
  "items_detected": [
    {
      "base_type": "...",
      "display_name": "...",
      "color": "...",
      "color_secondary": "...",
      "style": "...",
      "season": "...",
      "material": "...",
      "description": "...",
      "formality": 5,
      "vibes": ["...", "..."],
      "seasonality": "..."
    }
  ],
  "clipseg_prompt": "..." or null,
  "item_count": 1
}"""

        try:
            logger.info("Calling OpenAI API (comprehensive frame analysis - BATCHED)")
            result = self.analyze_with_vision(
                prompt=prompt,
                images=[image_data],
                max_tokens=800,
                temperature=0.5
            )
            
            # Validate and fill defaults
            if not isinstance(result, dict):
                raise ValueError(f"Unexpected response format: {type(result)}")
            
            # Handle case where response is wrapped
            if 'response' in result and isinstance(result['response'], str):
                try:
                    result = json.loads(result['response'])
                except json.JSONDecodeError:
                    raise ValueError("Could not parse response as JSON")
            
            # Ensure required fields
            if 'image_type' not in result:
                result['image_type'] = 'worn'  # Default
            
            if 'items_detected' not in result or not result['items_detected']:
                # Create minimal item from any available data
                result['items_detected'] = [{
                    'base_type': 'clothing item',
                    'display_name': 'clothing item',
                    'color': 'unknown',
                    'color_secondary': 'none',
                    'style': 'casual',
                    'season': 'all-season',
                    'material': 'cotton',
                    'description': 'Clothing item',
                    'formality': 5,
                    'vibes': ['versatile'],
                    'seasonality': 'all-season'
                }]
            
            # Fill in missing fields for each item
            for item in result['items_detected']:
                defaults = {
                    'base_type': 'clothing item',
                    'display_name': f"{item.get('color', '')} {item.get('base_type', 'item')}".strip(),
                    'color': 'unknown',
                    'color_secondary': 'none',
                    'style': 'casual',
                    'season': 'all-season',
                    'material': 'cotton',
                    'description': 'Clothing item',
                    'formality': 5,
                    'vibes': ['versatile'],
                    'seasonality': 'all-season'
                }
                for key, default_val in defaults.items():
                    if key not in item or not item[key]:
                        item[key] = default_val
            
            result['item_count'] = len(result['items_detected'])
            
            logger.info(f"✓ Comprehensive analysis: {result['image_type']}, {result['item_count']} item(s)")
            return result
            
        except Exception as e:
            logger.error(f"Comprehensive frame analysis failed: {e}")
            # Return safe defaults
            return {
                'image_type': 'worn',
                'items_detected': [{
                    'base_type': 'clothing item',
                    'display_name': 'clothing item',
                    'color': 'unknown',
                    'color_secondary': 'none',
                    'style': 'casual',
                    'season': 'all-season',
                    'material': 'cotton',
                    'description': 'Clothing item',
                    'formality': 5,
                    'vibes': ['versatile'],
                    'seasonality': 'all-season'
                }],
                'clipseg_prompt': 'clothing item being held',
                'item_count': 1,
                'error': str(e)
            }
    
    def extract_semantics_safe(self, image_data: bytes) -> Dict:
        """
        Extract semantic properties from clothing cutout (NO category determination).
        Category comes from segmentation, NOT from LLM.
        
        LLM focuses ONLY on:
        - color: Primary color
        - color_secondary: Secondary color (or "none")
        - style: casual/formal/athletic/streetwear/etc
        - base_type: Specific garment name (hoodie, jeans, t-shirt)
        - material: cotton/denim/leather/etc
        - formality: Integer 1-10
        - season: spring/summer/fall/winter/all-season
        - vibes: List of 2-3 aesthetic words
        
        Args:
            image_data: Raw image bytes (cutout PNG with alpha channel)
            
        Returns:
            Dict with semantic properties (or safe defaults on failure)
        """
        prompt = """Analyze this clothing item and extract its visual properties.

Do NOT determine what category it is (top/pants/dress) - just describe how it looks.

Respond with ONLY valid JSON:
{
  "color": "primary color",
  "color_secondary": "secondary color or none",
  "style": "casual | formal | athletic | streetwear | minimalist | preppy | edgy",
  "base_type": "specific garment name (hoodie, jeans, t-shirt, blazer, etc)",
  "material": "cotton | denim | leather | wool | polyester | silk | etc",
  "formality": 5,
  "season": "spring | summer | fall | winter | all-season",
  "vibes": ["aesthetic word 1", "aesthetic word 2"]
}"""
        
        try:
            logger.info("Calling OpenAI API (semantics extraction - NO category)")
            result = self.analyze_with_vision(
                prompt=prompt,
                images=[image_data],
                max_tokens=300,
                temperature=0.5,
                detail="low",
            )

            # Handle wrapped response
            if not isinstance(result, dict):
                raise ValueError(f"Unexpected response format: {type(result)}")
            
            if 'response' in result and isinstance(result['response'], str):
                try:
                    result = json.loads(result['response'])
                except json.JSONDecodeError as e:
                    logger.warning(f"JSON parsing failed: {e}")
                    return self._get_safe_semantics_defaults(parsing_failed=True, error=str(e))
            
            # Validate required fields
            required_keys = ['color', 'style', 'base_type', 'material', 'formality', 'season']
            
            for key in required_keys:
                if key not in result:
                    logger.warning(f"Missing semantic key: {key}")
                    return self._get_safe_semantics_defaults(parsing_failed=True, error=f"Missing key: {key}")
            
            # Fill optional fields
            if 'color_secondary' not in result:
                result['color_secondary'] = 'none'
            
            if 'vibes' not in result or not isinstance(result['vibes'], list):
                result['vibes'] = ['versatile']
            
            result['_parsing_failed'] = False
            
            logger.info(f"✓ Semantics extracted: {result.get('base_type', 'unknown')}, {result.get('color', 'unknown')}")
            return result
            
        except Exception as e:
            logger.error(f"Semantic extraction failed: {e}")
            return self._get_safe_semantics_defaults(parsing_failed=True, error=str(e))
    
    def _get_safe_semantics_defaults(self, parsing_failed: bool = True, error: str = "") -> Dict:
        """
        Return conservative defaults on LLM parsing failure.
        All fields → 'unknown' (not confident guesses like 'all-season').
        
        Args:
            parsing_failed: Whether parsing failed
            error: Error message
            
        Returns:
            Dict with safe defaults
        """
        return {
            'color': 'unknown',
            'color_secondary': 'none',
            'style': 'unknown',
            'base_type': 'unknown',
            'material': 'unknown',
            'formality': 5,  # Neutral middle value
            'season': 'unknown',  # Changed from 'all-season' - don't be confident
            'vibes': ['versatile'],  # Safe neutral vibe
            '_parsing_failed': parsing_failed,
            '_error': error
        }
    
    def analyze_clothing_semantics(self, image_path_or_data) -> Dict:
        """
        Analyze clothing item and extract 10 semantic descriptors
        
        Args:
            image_path_or_data: Path to image file (str/Path) or raw image bytes
            
        Returns:
            Dict with:
                - success: bool
                - semantics: Dict with 10 semantic keys
                - description: Natural language description for text embedding
                - error: Error message if failed
        """
        # Load prompt template
        prompt_path = Path(__file__).parent / "prompts" / "analyze_clothing_semantics.txt"
        try:
            with open(prompt_path, 'r') as f:
                prompt = f.read().strip()
        except FileNotFoundError:
            logger.error(f"Prompt file not found: {prompt_path}")
            return {
                'success': False,
                'error': f"Prompt template not found: {prompt_path}"
            }
        
        # Load image data
        try:
            if isinstance(image_path_or_data, (str, Path)):
                with open(image_path_or_data, 'rb') as f:
                    image_data = f.read()
            else:
                image_data = image_path_or_data
        except Exception as e:
            logger.error(f"Failed to load image: {e}")
            return {
                'success': False,
                'error': f"Failed to load image: {e}"
            }
        
        # Call OpenAI Vision API
        try:
            response = self.analyze_with_vision(
                prompt=prompt,
                images=[image_data],
                max_tokens=300,
                temperature=0.7,
                detail="low",
            )
            
            # Extract semantics from response
            if isinstance(response, dict):
                if 'type' in response:
                    # Direct JSON response with semantic keys
                    semantics = response
                elif 'response' in response:
                    # Wrapped response - try to parse as JSON
                    try:
                        import json
                        semantics = json.loads(response['response'])
                    except (json.JSONDecodeError, TypeError):
                        semantics = {}
                else:
                    semantics = {}
            else:
                semantics = {}
            
            # Validate we got the expected keys
            expected_keys = ['type', 'primary_color', 'secondary_color', 'material', 
                           'pattern', 'fit', 'style', 'feel', 'design_detail', 'occasion',
                           'formality', 'vibes', 'seasonality']
            
            if not all(key in semantics for key in expected_keys):
                logger.warning("Response missing some semantic keys")
                # Fill in missing keys with defaults
                for key in expected_keys:
                    if key not in semantics:
                        if key == 'formality':
                            semantics[key] = 5  # Default middle formality
                        elif key == 'vibes':
                            semantics[key] = ['versatile']  # Default neutral vibes
                        elif key == 'seasonality':
                            semantics[key] = 'all-season'  # Default all-season
                        else:
                            semantics[key] = 'unknown'
            
            # Build natural language description for text embedding
            description_parts = []
            if semantics.get('primary_color'):
                description_parts.append(semantics['primary_color'])
            if semantics.get('secondary_color') and semantics['secondary_color'].lower() not in ['none', 'unknown']:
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
            # Add vibes to description for richer text embedding
            if semantics.get('vibes') and isinstance(semantics['vibes'], list):
                vibes_str = ", ".join(semantics['vibes'])
                description_parts.append(f"({vibes_str})")
            if semantics.get('seasonality') and semantics['seasonality'].lower() not in ['unknown', 'all-season']:
                description_parts.append(f"suitable for {semantics['seasonality']}")
            
            description = " ".join(description_parts)
            
            # Extract color tone using computer vision
            try:
                from services.computer_vision import get_color_tone
                tone = get_color_tone(image_data)
                semantics['tone'] = tone
                logger.info(f"Color tone extracted: {tone}")
            except Exception as e:
                logger.warning(f"Failed to extract color tone: {e}")
                semantics['tone'] = 'neutral'  # Default to neutral
            
            logger.info(f"Successfully extracted semantics: {description}")
            return {
                'success': True,
                'semantics': semantics,
                'description': description,
                'semantic_count': len([v for v in semantics.values() if v and v.lower() not in ['none', 'unknown']])
            }
            
        except Exception as e:
            logger.error(f"Semantic analysis failed: {e}")
            return {
                'success': False,
                'error': str(e)
            }

    # ------------------------------------------------------------------
    # Async method variants — mirror sync methods using AsyncOpenAI
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_json_response(content: str) -> Dict:
        """Shared JSON parsing for both sync and async response handling."""
        cleaned = content.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned.replace("```json", "").replace("```", "").strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned.replace("```", "").strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return {"response": content}

    def _build_vision_messages(self, prompt: str, images: List[bytes],
                               system_message: Optional[str], detail: str) -> list:
        """Build messages array for vision API calls (shared by sync and async)."""
        image_content = []
        for img_data in images:
            base64_image = self.encode_image(img_data)
            image_content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{base64_image}",
                    "detail": detail,
                }
            })
        return [
            {
                "role": "system",
                "content": system_message if system_message is not None else self._DEFAULT_VISION_SYSTEM,
            },
            {
                "role": "user",
                "content": [{"type": "text", "text": prompt}, *image_content]
            }
        ]

    @classmethod
    def _validate_comprehensive_result(cls, result: Dict) -> Dict:
        """Validate and fill defaults for comprehensive frame analysis (shared by sync and async)."""
        if not isinstance(result, dict):
            raise ValueError(f"Unexpected response format: {type(result)}")

        if 'response' in result and isinstance(result['response'], str):
            try:
                result = json.loads(result['response'])
            except json.JSONDecodeError:
                raise ValueError("Could not parse response as JSON")

        if 'image_type' not in result:
            result['image_type'] = 'worn'

        if 'items_detected' not in result or not result['items_detected']:
            result['items_detected'] = [cls._DEFAULT_FRAME_ITEM.copy()]

        for item in result['items_detected']:
            defaults = cls._DEFAULT_FRAME_ITEM.copy()
            defaults['display_name'] = f"{item.get('color', '')} {item.get('base_type', 'item')}".strip()
            for key, default_val in defaults.items():
                if key not in item or not item[key]:
                    item[key] = default_val

        result['item_count'] = len(result['items_detected'])
        return result

    @classmethod
    def _comprehensive_error_fallback(cls, error: Exception) -> Dict:
        """Return safe defaults when comprehensive analysis fails."""
        return {
            'image_type': 'worn',
            'items_detected': [cls._DEFAULT_FRAME_ITEM.copy()],
            'clipseg_prompt': 'clothing item being held',
            'item_count': 1,
            'error': str(error)
        }

    @staticmethod
    def _build_semantics_description(semantics: Dict) -> str:
        """Build natural language description from semantics dict (shared by sync and async)."""
        parts = []
        if semantics.get('primary_color'):
            parts.append(semantics['primary_color'])
        if semantics.get('secondary_color') and semantics['secondary_color'].lower() not in ['none', 'unknown']:
            parts.append(f"and {semantics['secondary_color']}")
        if semantics.get('pattern'):
            parts.append(semantics['pattern'])
        if semantics.get('material'):
            parts.append(semantics['material'])
        if semantics.get('type'):
            parts.append(semantics['type'])
        if semantics.get('fit'):
            parts.append(f"with {semantics['fit']} fit")
        if semantics.get('style'):
            parts.append(f"{semantics['style']} style")
        if semantics.get('feel'):
            parts.append(f"{semantics['feel']} feel")
        if semantics.get('design_detail'):
            parts.append(semantics['design_detail'])
        if semantics.get('occasion'):
            parts.append(f"for {semantics['occasion']}")
        if semantics.get('vibes') and isinstance(semantics['vibes'], list):
            parts.append(f"({', '.join(semantics['vibes'])})")
        if semantics.get('seasonality') and semantics['seasonality'].lower() not in ['unknown', 'all-season']:
            parts.append(f"suitable for {semantics['seasonality']}")
        return " ".join(parts)

    async def analyze_with_vision_async(
        self,
        prompt: str,
        images: List[bytes],
        max_tokens: int = 1000,
        temperature: float = 0.7,
        response_format: Optional[Dict] = None,
        system_message: Optional[str] = None,
        detail: str = "auto",
    ) -> Dict:
        """Async version of analyze_with_vision. Uses AsyncOpenAI client."""
        messages = self._build_vision_messages(prompt, images, system_message, detail)

        try:
            logger.info(f"Calling OpenAI API async with {len(images)} images")
            api_kwargs = dict(
                model=self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            if response_format:
                api_kwargs["response_format"] = response_format
            response = await async_call_with_retry(self.async_client, **api_kwargs)

            finish_reason = response.choices[0].finish_reason
            if finish_reason == "length":
                logger.warning("OpenAI async response truncated (hit max_tokens limit)")
            content = response.choices[0].message.content

            if content is None:
                logger.warning("OpenAI async returned None content")
                return {"response": ""}

            result = self._parse_json_response(content)
            logger.info("Successfully parsed async JSON response")
            return result

        except Exception as e:
            logger.error(f"OpenAI async vision call failed: {e}")
            raise

    async def analyze_with_text_async(
        self,
        prompt: str,
        max_tokens: int = 500,
        temperature: float = 0.7,
        system_message: Optional[str] = None,
        model: Optional[str] = None,
        response_format: Optional[Dict] = None,
    ) -> Dict:
        """Async version of analyze_with_text. Uses AsyncOpenAI client."""
        try:
            logger.info("Calling OpenAI API async (text-only)")
            messages = []
            if system_message is not None:
                messages.append({"role": "system", "content": system_message})
            messages.append({"role": "user", "content": prompt})
            kwargs = dict(
                model=model or self.model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            if response_format:
                kwargs["response_format"] = response_format
            response = await async_call_with_retry(self.async_client, **kwargs)

            finish_reason = response.choices[0].finish_reason
            if finish_reason == "length":
                logger.warning("OpenAI async text response truncated (hit max_tokens limit)")

            content = response.choices[0].message.content

            try:
                result = json.loads(content)
                if isinstance(result, dict):
                    result['_finish_reason'] = finish_reason
                return result
            except json.JSONDecodeError:
                return {"response": content, "_finish_reason": finish_reason}

        except Exception as e:
            logger.error(f"OpenAI async text call failed: {e}")
            raise

    async def analyze_frame_comprehensive_async(
        self,
        image_data: bytes,
        include_clipseg_prompt: bool = True,
    ) -> Dict:
        """Async version of analyze_frame_comprehensive. Uses AsyncOpenAI client."""
        try:
            logger.info("Calling OpenAI API async (comprehensive frame analysis)")
            result = await self.analyze_with_vision_async(
                prompt=self._COMPREHENSIVE_PROMPT,
                images=[image_data],
                max_tokens=800,
                temperature=0.5,
            )
            result = self._validate_comprehensive_result(result)
            logger.info(f"Async comprehensive analysis: {result['image_type']}, {result['item_count']} item(s)")
            return result

        except Exception as e:
            logger.error(f"Async comprehensive frame analysis failed: {e}")
            return self._comprehensive_error_fallback(e)

    async def analyze_clothing_semantics_async(self, image_path_or_data) -> Dict:
        """Async version of analyze_clothing_semantics. Uses AsyncOpenAI client."""
        prompt_path = Path(__file__).parent / "prompts" / "analyze_clothing_semantics.txt"
        try:
            with open(prompt_path, 'r') as f:
                prompt = f.read().strip()
        except FileNotFoundError:
            logger.error(f"Prompt file not found: {prompt_path}")
            return {'success': False, 'error': f"Prompt template not found: {prompt_path}"}

        try:
            if isinstance(image_path_or_data, (str, Path)):
                with open(image_path_or_data, 'rb') as f:
                    image_data = f.read()
            else:
                image_data = image_path_or_data
        except Exception as e:
            logger.error(f"Failed to load image: {e}")
            return {'success': False, 'error': f"Failed to load image: {e}"}

        try:
            response = await self.analyze_with_vision_async(
                prompt=prompt,
                images=[image_data],
                max_tokens=300,
                temperature=0.7,
                detail="low",
            )

            if isinstance(response, dict):
                if 'type' in response:
                    semantics = response
                elif 'response' in response:
                    try:
                        semantics = json.loads(response['response'])
                    except (json.JSONDecodeError, TypeError):
                        semantics = {}
                else:
                    semantics = {}
            else:
                semantics = {}

            expected_keys = ['type', 'primary_color', 'secondary_color', 'material',
                           'pattern', 'fit', 'style', 'feel', 'design_detail', 'occasion',
                           'formality', 'vibes', 'seasonality']

            if not all(key in semantics for key in expected_keys):
                logger.warning("Async response missing some semantic keys")
                for key in expected_keys:
                    if key not in semantics:
                        if key == 'formality':
                            semantics[key] = 5
                        elif key == 'vibes':
                            semantics[key] = ['versatile']
                        elif key == 'seasonality':
                            semantics[key] = 'all-season'
                        else:
                            semantics[key] = 'unknown'

            description = self._build_semantics_description(semantics)

            try:
                from services.computer_vision import get_color_tone
                tone = await asyncio.to_thread(get_color_tone, image_data)
                semantics['tone'] = tone
            except Exception as e:
                logger.warning(f"Failed to extract color tone: {e}")
                semantics['tone'] = 'neutral'

            logger.info(f"Async semantics extracted: {description}")
            return {
                'success': True,
                'semantics': semantics,
                'description': description,
                'semantic_count': len([v for v in semantics.values() if v and v.lower() not in ['none', 'unknown']])
            }

        except Exception as e:
            logger.error(f"Async semantic analysis failed: {e}")
            return {'success': False, 'error': str(e)}
