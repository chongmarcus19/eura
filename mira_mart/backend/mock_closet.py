"""DEPRECATED: Mock closet replaced by real Mira backend closet."""


def get_user_closet(user_id: str = "mock-user-001"):
    raise NotImplementedError("Use MiraClient.get_closet_items() instead")


def get_closet_item(item_id: str):
    raise NotImplementedError("Use MiraClient.get_closet_items() instead")


MOCK_CLOSET_ITEMS = [
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "bottoms",
        "color": "blue",
        "style": "casual",
        "season": "all-season",
        "material": "denim",
        "brand": "Levi's",
        "description": "Blue denim jeans",
        "image_url": "https://via.placeholder.com/300x400/4169E1/FFFFFF?text=Blue+Jeans",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "outerwear",
        "color": "black",
        "style": "formal",
        "season": "all-season",
        "material": "wool",
        "brand": "Calvin Klein",
        "description": "Black blazer",
        "image_url": "https://via.placeholder.com/300x400/000000/FFFFFF?text=Black+Blazer",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "shoes",
        "color": "brown",
        "style": "casual",
        "season": "all-season",
        "material": "leather",
        "brand": "Clarks",
        "description": "Brown leather boots",
        "image_url": "https://via.placeholder.com/300x400/8B4513/FFFFFF?text=Brown+Boots",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "tops",
        "color": "navy",
        "style": "formal",
        "season": "all-season",
        "material": "cotton",
        "brand": "Uniqlo",
        "description": "Navy dress shirt",
        "image_url": "https://via.placeholder.com/300x400/000080/FFFFFF?text=Navy+Shirt",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "bottoms",
        "color": "gray",
        "style": "casual",
        "season": "all-season",
        "material": "cotton",
        "brand": "Nike",
        "description": "Gray sweatpants",
        "image_url": "https://via.placeholder.com/300x400/808080/FFFFFF?text=Gray+Sweatpants",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "outerwear",
        "color": "navy",
        "style": "casual",
        "season": "winter",
        "material": "polyester",
        "brand": "The North Face",
        "description": "Navy puffer jacket",
        "image_url": "https://via.placeholder.com/300x400/000080/FFFFFF?text=Navy+Jacket",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "shoes",
        "color": "black",
        "style": "formal",
        "season": "all-season",
        "material": "leather",
        "brand": "Cole Haan",
        "description": "Black dress shoes",
        "image_url": "https://via.placeholder.com/300x400/000000/FFFFFF?text=Black+Shoes",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "accessories",
        "color": "black",
        "style": "casual",
        "season": "all-season",
        "material": "leather",
        "brand": "Fossil",
        "description": "Black leather belt",
        "image_url": "https://via.placeholder.com/300x400/000000/FFFFFF?text=Black+Belt",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "bottoms",
        "color": "beige",
        "style": "casual",
        "season": "all-season",
        "material": "cotton",
        "brand": "Dockers",
        "description": "Beige khaki shorts",
        "image_url": "https://via.placeholder.com/300x400/F5F5DC/000000?text=Khaki+Shorts",
    },
    {
        "item_id": str(uuid.uuid4()),
        "user_id": "mock-user-001",
        "category": "tops",
        "color": "gray",
        "style": "casual",
        "season": "all-season",
        "material": "cotton",
        "brand": "H&M",
        "description": "Gray v-neck t-shirt",
        "image_url": "https://via.placeholder.com/300x400/808080/FFFFFF?text=Gray+Tee",
    },
]


def get_user_closet(user_id: str = "mock-user-001") -> List[Dict[str, Any]]:
    """Get all closet items for a user"""
    return [item for item in MOCK_CLOSET_ITEMS if item["user_id"] == user_id]


def get_closet_item(item_id: str) -> Dict[str, Any]:
    """Get a specific closet item by ID"""
    for item in MOCK_CLOSET_ITEMS:
        if item["item_id"] == item_id:
            return item
    return None
