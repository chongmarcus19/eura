"""DEPRECATED: Gaps now come from main Mira backend via mira_client.py"""


def get_all_gaps():
    raise NotImplementedError("Use MiraClient.get_gaps() instead")


def get_gap_by_id(gap_id):
    raise NotImplementedError("Use MiraClient.get_enriched_gaps() instead")


class GapDefinition:
    """Represents a wardrobe gap"""
    
    def __init__(
        self, 
        gap_id: str,
        title: str,
        description: str,
        keywords: List[str],
        color: str = None,
        category: str = None,
        brands: List[str] = None
    ):
        self.gap_id = gap_id
        self.title = title
        self.description = description
        self.keywords = keywords
        self.color = color
        self.category = category
        self.brands = brands or []
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for API responses"""
        return {
            "gap_id": self.gap_id,
            "title": self.title,
            "description": self.description,
            "keywords": self.keywords,
            "color": self.color,
            "category": self.category,
            "brands": self.brands
        }
    
    def get_search_query(self) -> str:
        """Generate search query for this gap"""
        query_parts = [self.title]
        
        # Add brand preference if specified
        if self.brands:
            brand_filter = " OR ".join(self.brands)
            query_parts.append(f"({brand_filter})")
        
        return " ".join(query_parts)


# V1 Hardcoded Gaps
# NOTE: Only using one brand per gap to conserve API calls during testing
# TESTING MODE: Limited to 1 gap to minimize SerpAPI usage
WARDROBE_GAPS = [
    GapDefinition(
        gap_id="white-tshirt",
        title="White T-Shirt",
        description="A classic white crew neck t-shirt - the ultimate wardrobe essential",
        keywords=["white t shirt", "crew neck", "cotton", "basic tee"],
        color="white",
        category="tops",
        brands=["Uniqlo"]  # "Calvin Klein", "Nike"
    )
    
    # DISABLED FOR TESTING - Uncomment to add more gaps
    # GapDefinition(
    #     gap_id="black-jeans",
    #     title="Black Jeans",
    #     description="Versatile black denim that goes with everything",
    #     keywords=["black jeans", "denim", "slim fit", "straight leg"],
    #     color="black",
    #     category="bottoms",
    #     brands=["Levi's"]
    # ),
    # 
    # GapDefinition(
    #     gap_id="everyday-sneakers",
    #     title="Everyday Sneakers",
    #     description="Comfortable white sneakers for daily wear",
    #     keywords=["white sneakers", "casual sneakers", "low top"],
    #     color="white",
    #     category="shoes",
    #     brands=["Nike"]
    # ),
]


def get_all_gaps() -> List[Dict[str, Any]]:
    """Get all wardrobe gaps as dictionaries"""
    return [gap.to_dict() for gap in WARDROBE_GAPS]


def get_gap_by_id(gap_id: str) -> GapDefinition:
    """Get a specific gap by ID"""
    for gap in WARDROBE_GAPS:
        if gap.gap_id == gap_id:
            return gap
    return None
