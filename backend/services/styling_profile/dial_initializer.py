"""
Dial Initialization Service
Converts Pinterest style preferences to 5-dial values (0-10 scale)

The 5 dials:
1. structured_relaxed (0=structured/formal, 10=relaxed/casual)
2. minimal_maximal (0=minimal, 10=maximal/bold)
3. quiet_loud (0=quiet/subtle, 10=loud/statement)
4. classic_experimental (0=classic/timeless, 10=experimental/trendy)
5. contrast (0=low contrast/tonal, 10=high contrast/bold)
"""

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class DialInitializer:
    """Converts Pinterest style data to dial values"""
    
    # Keywords that influence each dial
    STRUCTURED_KEYWORDS = {
        "relaxed": ["relaxed", "oversized", "loose", "casual", "comfortable", "athleisure", "loungewear"],
        "structured": ["tailored", "fitted", "blazer", "formal", "suit", "dress shirt", "sharp", "clean lines"]
    }
    
    MINIMAL_KEYWORDS = {
        "minimal": ["minimal", "minimalist", "simple", "clean", "understated", "monochrome", "essential"],
        "maximal": ["layered", "accessories", "bold", "statement", "maximalist", "eclectic", "ornate"]
    }
    
    QUIET_KEYWORDS = {
        "quiet": ["subtle", "neutral", "understated", "tonal", "muted", "quiet luxury", "stealth"],
        "loud": ["graphic", "logo", "bright", "neon", "statement", "eye-catching", "bold prints"]
    }
    
    CLASSIC_KEYWORDS = {
        "classic": ["timeless", "classic", "traditional", "heritage", "vintage", "preppy", "ivy"],
        "experimental": ["streetwear", "avant-garde", "trendy", "experimental", "futuristic", "edgy", "modern"]
    }
    
    # Formality mapping
    FORMALITY_TO_STRUCTURED = {
        "very casual": 8.5,
        "casual": 7.5,
        "smart-casual": 5.0,
        "business casual": 3.5,
        "formal": 2.0,
        "very formal": 1.0
    }
    
    # Fit preferences to structured_relaxed
    FIT_TO_STRUCTURED = {
        "oversized": 9.0,
        "relaxed": 8.0,
        "loose": 8.0,
        "regular": 5.0,
        "fitted": 3.0,
        "slim": 2.5,
        "tailored": 2.0,
        "tight": 1.5
    }
    
    # Pattern preferences influence quiet_loud
    PATTERN_TO_QUIET_LOUD = {
        "solid": 2.0,
        "tonal": 3.0,
        "subtle stripe": 4.0,
        "plaid": 5.0,
        "striped": 5.5,
        "check": 6.0,
        "graphic": 8.0,
        "logo": 8.5,
        "bold print": 9.0,
        "neon": 9.5
    }
    
    @staticmethod
    def initialize_from_pinterest(style_prefs: Dict) -> Dict[str, float]:
        """
        Convert Pinterest style preferences to dial values.
        
        Args:
            style_prefs: Dictionary from user_style_dna.style_preferences
            
        Returns:
            Dictionary with 5 dial values (0-10 scale)
        """
        logger.info(f"Initializing dials from Pinterest data: {style_prefs.get('overall_style', 'unknown')}")
        
        # Start with neutral defaults
        dials = {
            "structured_relaxed": 5.0,
            "minimal_maximal": 5.0,
            "quiet_loud": 5.0,
            "classic_experimental": 5.0,
            "contrast": 5.0
        }
        
        # Extract fields
        overall_style = style_prefs.get("overall_style", "").lower()
        keywords = [k.lower() for k in style_prefs.get("style_keywords", [])]
        fits = [f.lower() for f in style_prefs.get("preferred_fits", [])]
        patterns = [p.lower() for p in style_prefs.get("patterns", [])]
        formality = style_prefs.get("formality_range", "").lower()
        color_palette = style_prefs.get("color_palette", [])
        
        # 1. STRUCTURED_RELAXED
        structured_scores = []
        
        # From formality
        for key, value in DialInitializer.FORMALITY_TO_STRUCTURED.items():
            if key in formality:
                structured_scores.append(value)
                break
        
        # From fits
        for fit in fits:
            if fit in DialInitializer.FIT_TO_STRUCTURED:
                structured_scores.append(DialInitializer.FIT_TO_STRUCTURED[fit])
        
        # From keywords
        relaxed_count = sum(1 for kw in keywords if any(r in kw for r in DialInitializer.STRUCTURED_KEYWORDS["relaxed"]))
        structured_count = sum(1 for kw in keywords if any(s in kw for s in DialInitializer.STRUCTURED_KEYWORDS["structured"]))
        
        if relaxed_count + structured_count > 0:
            keyword_score = 5.0 + (relaxed_count - structured_count) * 1.5
            structured_scores.append(max(0, min(10, keyword_score)))
        
        if structured_scores:
            dials["structured_relaxed"] = sum(structured_scores) / len(structured_scores)
        
        # 2. MINIMAL_MAXIMAL
        minimal_scores = []
        
        minimal_count = sum(1 for kw in keywords if any(m in kw for m in DialInitializer.MINIMAL_KEYWORDS["minimal"]))
        maximal_count = sum(1 for kw in keywords if any(m in kw for m in DialInitializer.MINIMAL_KEYWORDS["maximal"]))
        
        if minimal_count + maximal_count > 0:
            keyword_score = 5.0 + (maximal_count - minimal_count) * 2.0
            minimal_scores.append(max(0, min(10, keyword_score)))
        
        # Minimal styles typically have limited color palettes
        if len(color_palette) <= 3:
            minimal_scores.append(3.0)
        elif len(color_palette) >= 6:
            minimal_scores.append(7.5)
        
        if minimal_scores:
            dials["minimal_maximal"] = sum(minimal_scores) / len(minimal_scores)
        
        # 3. QUIET_LOUD
        quiet_scores = []
        
        quiet_count = sum(1 for kw in keywords if any(q in kw for q in DialInitializer.QUIET_KEYWORDS["quiet"]))
        loud_count = sum(1 for kw in keywords if any(l in kw for l in DialInitializer.QUIET_KEYWORDS["loud"]))
        
        if quiet_count + loud_count > 0:
            keyword_score = 5.0 + (loud_count - quiet_count) * 2.0
            quiet_scores.append(max(0, min(10, keyword_score)))
        
        # From patterns
        for pattern in patterns:
            if pattern in DialInitializer.PATTERN_TO_QUIET_LOUD:
                quiet_scores.append(DialInitializer.PATTERN_TO_QUIET_LOUD[pattern])
        
        if quiet_scores:
            dials["quiet_loud"] = sum(quiet_scores) / len(quiet_scores)
        
        # 4. CLASSIC_EXPERIMENTAL
        classic_scores = []
        
        classic_count = sum(1 for kw in keywords if any(c in kw for c in DialInitializer.CLASSIC_KEYWORDS["classic"]))
        experimental_count = sum(1 for kw in keywords if any(e in kw for e in DialInitializer.CLASSIC_KEYWORDS["experimental"]))
        
        if classic_count + experimental_count > 0:
            keyword_score = 5.0 + (experimental_count - classic_count) * 2.0
            classic_scores.append(max(0, min(10, keyword_score)))
        
        # Streetwear, athleisure = more experimental
        if any(word in overall_style for word in ["streetwear", "urban", "athleisure", "avant-garde"]):
            classic_scores.append(7.5)
        
        # Traditional styles = more classic
        if any(word in overall_style for word in ["classic", "preppy", "traditional", "ivy", "heritage"]):
            classic_scores.append(2.5)
        
        if classic_scores:
            dials["classic_experimental"] = sum(classic_scores) / len(classic_scores)
        
        # 5. CONTRAST
        contrast_scores = []
        
        # Analyze color palette for contrast
        if color_palette:
            dark_colors = sum(1 for c in color_palette if any(d in c.lower() for d in ["black", "navy", "dark", "charcoal"]))
            light_colors = sum(1 for c in color_palette if any(l in c.lower() for l in ["white", "cream", "beige", "light", "pale"]))
            
            # High contrast = both darks and lights
            if dark_colors >= 1 and light_colors >= 1:
                contrast_scores.append(7.5)
            # All darks or all lights = low contrast
            elif dark_colors == len(color_palette) or light_colors == len(color_palette):
                contrast_scores.append(3.0)
            # Tonal palette
            else:
                contrast_scores.append(5.0)
        
        # Minimal + quiet usually = low contrast
        if dials["minimal_maximal"] < 4.0 and dials["quiet_loud"] < 4.0:
            contrast_scores.append(3.5)
        
        # Loud style often = high contrast
        if dials["quiet_loud"] > 7.0:
            contrast_scores.append(8.0)
        
        if contrast_scores:
            dials["contrast"] = sum(contrast_scores) / len(contrast_scores)
        
        # Round to 1 decimal place
        for key in dials:
            dials[key] = round(dials[key], 1)
        
        logger.info(f"Generated dials: {dials}")
        return dials
    
    @staticmethod
    def get_dial_explanation(dial_name: str, value: float) -> str:
        """Get human-readable explanation of what a dial value means"""
        
        explanations = {
            "structured_relaxed": {
                "low": "Prefers structured, tailored, and formal silhouettes",
                "mid": "Balanced between structured and relaxed fits",
                "high": "Prefers relaxed, oversized, and casual fits"
            },
            "minimal_maximal": {
                "low": "Minimalist aesthetic with clean, simple pieces",
                "mid": "Balanced approach to styling complexity",
                "high": "Maximalist style with bold, layered looks"
            },
            "quiet_loud": {
                "low": "Subtle, understated, quiet luxury aesthetic",
                "mid": "Mix of statement and subtle pieces",
                "high": "Bold, eye-catching, statement-making style"
            },
            "classic_experimental": {
                "low": "Classic, timeless, traditional style",
                "mid": "Mix of classic foundations and modern touches",
                "high": "Experimental, trendy, fashion-forward approach"
            },
            "contrast": {
                "low": "Prefers tonal, low-contrast color combinations",
                "mid": "Moderate contrast in outfit color schemes",
                "high": "High contrast, bold color pairings"
            }
        }
        
        if dial_name not in explanations:
            return "Unknown dial"
        
        category = "low" if value < 4.0 else "high" if value > 6.0 else "mid"
        return explanations[dial_name][category]
