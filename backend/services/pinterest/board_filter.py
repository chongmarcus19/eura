"""
Pinterest Board Filter.

Smart detection of fashion-related boards based on:
1. Board name keyword matching
2. Exclusion of non-fashion categories

This is used to automatically identify which Pinterest boards
contain fashion/outfit inspiration without requiring manual selection.
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


# Keywords for fashion board detection
FASHION_KEYWORDS = {
    # Strong fashion indicators (high confidence)
    "include_strong": [
        "outfit",
        "outfits",
        "ootd",
        "fashion",
        "style",
        "clothes",
        "clothing",
        "wardrobe",
        "closet",
        "wear",
        "wearing",
        "dress",
        "dresses",
        "streetwear",
        "streetstyle",
        "street style",
        "menswear",
        "womenswear",
        "mens fashion",
        "womens fashion",
        "men's fashion",
        "women's fashion",
        "capsule wardrobe",
        "minimalist style",
        "aesthetic",
    ],
    # Moderate fashion indicators (medium confidence)
    "include_moderate": [
        "look",
        "looks",
        "inspo",
        "inspiration",
        "fit",
        "fits",
        "casual",
        "formal",
        "business",
        "work wear",
        "workwear",
        "summer",
        "winter",
        "fall",
        "spring",
        "autumn",  # Seasonal fashion
        "shoes",
        "sneakers",
        "boots",
        "heels",
        "footwear",
        "accessories",
        "bags",
        "handbags",
        "jewelry",
        "watches",
        "denim",
        "leather",
        "vintage",
        "retro",
        "bohemian",
        "boho",
        "preppy",
        "grunge",
        "chic",
        "elegant",
        "classy",
        "athleisure",
        "activewear",
        "sportswear",
        "gym",
        "layering",
        "cozy",
        "comfy",
    ],
    # Specific clothing categories
    "include_clothing": [
        "jacket",
        "jackets",
        "coat",
        "coats",
        "blazer",
        "blazers",
        "shirt",
        "shirts",
        "blouse",
        "blouses",
        "top",
        "tops",
        "pants",
        "trousers",
        "jeans",
        "shorts",
        "skirt",
        "skirts",
        "sweater",
        "sweaters",
        "hoodie",
        "hoodies",
        "cardigan",
        "suit",
        "suits",
        "tuxedo",
        "formal wear",
        "t-shirt",
        "tshirt",
        "tee",
    ],
    # Categories to exclude (not fashion-related)
    "exclude": [
        # Food & Cooking
        "recipe",
        "recipes",
        "food",
        "cooking",
        "baking",
        "meal",
        "meals",
        "dinner",
        "lunch",
        "breakfast",
        "dessert",
        "snack",
        "drink",
        "cocktail",
        "kitchen",
        "restaurant",
        # Home & Decor
        "home",
        "decor",
        "interior",
        "furniture",
        "room",
        "bedroom",
        "bathroom",
        "living room",
        "kitchen",
        "garden",
        "gardening",
        "plant",
        "plants",
        "diy",
        "craft",
        "crafts",
        "handmade",
        # Travel & Places
        "travel",
        "vacation",
        "trip",
        "destination",
        "places",
        "city",
        "beach",
        "mountain",
        "nature",
        "landscape",
        "photography",
        # Family & Pets
        "kids",
        "children",
        "baby",
        "babies",
        "parenting",
        "family",
        "pet",
        "pets",
        "dog",
        "dogs",
        "cat",
        "cats",
        "animal",
        "animals",
        # Beauty (separate from fashion)
        "makeup",
        "skincare",
        "hair",
        "hairstyle",
        "nail",
        "nails",
        "tattoo",
        # Events
        "wedding",
        "party",
        "birthday",
        "christmas",
        "holiday",
        "halloween",
        # Entertainment
        "movie",
        "movies",
        "tv",
        "music",
        "book",
        "books",
        "art",
        "artist",
        "quote",
        "quotes",
        "meme",
        "memes",
        "funny",
        # Vehicles & Tech
        "car",
        "cars",
        "motorcycle",
        "tech",
        "gadget",
        "phone",
        # Fitness (not clothing-focused)
        "workout",
        "exercise",
        "fitness",
        "yoga",
        "meditation",
        # Other
        "architecture",
        "design",
        "graphic",
        "illustration",
        "drawing",
    ],
    # Ambiguous terms (need more context)
    "ambiguous": [
        "aesthetic",
        "mood",
        "vibe",
        "vibes",
        "goals",
        "dream",
        "black",
        "white",
        "color",
        "colors",
    ],
}


class BoardFilter:
    """
    Filter Pinterest boards to identify fashion-related content.

    Usage:
        filter = BoardFilter()

        # Check single board
        is_fashion, confidence = filter.is_fashion_board("Fall Outfit Inspo")

        # Filter list of boards
        fashion_boards = filter.filter_fashion_boards(boards)
    """

    def __init__(self, custom_keywords: dict[str, list[str]] = None):
        """
        Initialize board filter.

        Args:
            custom_keywords: Optional custom keywords to merge with defaults
        """
        self.keywords = FASHION_KEYWORDS.copy()

        if custom_keywords:
            for key, words in custom_keywords.items():
                if key in self.keywords:
                    self.keywords[key].extend(words)
                else:
                    self.keywords[key] = words

        # Pre-compile regex patterns for efficiency
        self._compile_patterns()

    def _compile_patterns(self):
        """Compile regex patterns for keyword matching"""
        # Combine all include keywords
        all_include = (
            self.keywords["include_strong"] + self.keywords["include_moderate"] + self.keywords["include_clothing"]
        )

        # Create word boundary patterns
        self._include_strong_pattern = self._create_pattern(self.keywords["include_strong"])
        self._include_moderate_pattern = self._create_pattern(
            self.keywords["include_moderate"] + self.keywords["include_clothing"]
        )
        self._exclude_pattern = self._create_pattern(self.keywords["exclude"])

    def _create_pattern(self, words: list[str]) -> re.Pattern:
        """Create compiled regex pattern for word list"""
        # Escape special characters and join with OR
        escaped = [re.escape(word) for word in words]
        pattern = r"\b(" + "|".join(escaped) + r")\b"
        return re.compile(pattern, re.IGNORECASE)

    def is_fashion_board(self, board_name: str, board_description: str = None) -> tuple[bool, float]:
        """
        Determine if a board is fashion-related.

        Args:
            board_name: Name of the Pinterest board
            board_description: Optional board description

        Returns:
            Tuple of (is_fashion: bool, confidence: float)
            - is_fashion: True if board appears fashion-related
            - confidence: 0.0-1.0 confidence score
        """
        # Combine name and description for analysis
        text = board_name.lower()
        if board_description:
            text += " " + board_description.lower()

        # Check for exclusion keywords first (higher priority)
        exclude_matches = self._exclude_pattern.findall(text)
        if exclude_matches:
            # Found exclusion keyword
            logger.debug(f"Board '{board_name}' excluded due to: {exclude_matches}")
            return False, 0.9

        # Check for strong fashion indicators
        strong_matches = self._include_strong_pattern.findall(text)
        if strong_matches:
            logger.debug(f"Board '{board_name}' matched strong: {strong_matches}")
            return True, 0.95

        # Check for moderate fashion indicators
        moderate_matches = self._include_moderate_pattern.findall(text)
        if moderate_matches:
            # More matches = higher confidence
            confidence = min(0.6 + (len(moderate_matches) * 0.1), 0.85)
            logger.debug(f"Board '{board_name}' matched moderate: {moderate_matches}")
            return True, confidence

        # No matches either way - ambiguous
        # Default to including with low confidence (let FashionCLIP filter individual pins)
        logger.debug(f"Board '{board_name}' is ambiguous")
        return True, 0.3

    def filter_fashion_boards(
        self, boards: list[dict[str, Any]], min_confidence: float = 0.0, include_ambiguous: bool = True
    ) -> list[dict[str, Any]]:
        """
        Filter a list of boards to only fashion-related ones.

        Args:
            boards: List of board dicts from Pinterest API
            min_confidence: Minimum confidence to include (0.0-1.0)
            include_ambiguous: Whether to include ambiguous boards (low confidence)

        Returns:
            List of boards with added 'is_fashion' and 'fashion_confidence' fields
        """
        fashion_boards = []

        for board in boards:
            name = board.get("name", "")
            description = board.get("description", "")

            is_fashion, confidence = self.is_fashion_board(name, description)

            # Add classification to board
            board["is_fashion"] = is_fashion
            board["fashion_confidence"] = confidence

            if is_fashion and confidence >= min_confidence:
                if include_ambiguous or confidence >= 0.5:
                    fashion_boards.append(board)

        # Sort by confidence (highest first)
        fashion_boards.sort(key=lambda b: b["fashion_confidence"], reverse=True)

        logger.info(f"Filtered {len(fashion_boards)} fashion boards from {len(boards)} total")

        return fashion_boards

    def get_board_classification_summary(self, boards: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Get summary of board classification results.

        Args:
            boards: List of boards (should have is_fashion and fashion_confidence)

        Returns:
            Summary dict with counts and categorized board names
        """
        high_confidence = []
        medium_confidence = []
        low_confidence = []
        excluded = []

        for board in boards:
            name = board.get("name", "Unknown")
            is_fashion = board.get("is_fashion", False)
            confidence = board.get("fashion_confidence", 0)

            if not is_fashion:
                excluded.append(name)
            elif confidence >= 0.8:
                high_confidence.append(name)
            elif confidence >= 0.5:
                medium_confidence.append(name)
            else:
                low_confidence.append(name)

        return {
            "total_boards": len(boards),
            "fashion_boards": len(boards) - len(excluded),
            "excluded_boards": len(excluded),
            "high_confidence": high_confidence,
            "medium_confidence": medium_confidence,
            "low_confidence": low_confidence,
            "excluded": excluded,
        }


# Convenience function for quick board checking
def is_fashion_board(board_name: str, board_description: str = None) -> tuple[bool, float]:
    """
    Quick check if a board name indicates fashion content.

    Args:
        board_name: Name of the board
        board_description: Optional description

    Returns:
        Tuple of (is_fashion, confidence)
    """
    return BoardFilter().is_fashion_board(board_name, board_description)
