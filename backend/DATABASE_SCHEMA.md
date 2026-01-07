# Mira Closet Database Schema

## Overview
The database consists of **4 interconnected tables** that manage users, their clothing items, and outfit combinations.

---

## Visual Schema Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           MIRA DATABASE SCHEMA                              │
└─────────────────────────────────────────────────────────────────────────────┘


┌──────────────────────────────────┐
│           USERS                  │
│──────────────────────────────────│
│ PK  user_id (UUID)              │◄─────────────┐
│     name (VARCHAR)               │              │
│     style_preferences (JSONB)    │              │
│     color_preferences (JSONB)    │              │
│     created_at (TIMESTAMP)       │              │
│     updated_at (TIMESTAMP)       │              │
└──────────────────────────────────┘              │
         │                                         │
         │ 1:N                                     │
         │                                         │
         ▼                                         │
┌──────────────────────────────────┐              │
│       CLOSET_ITEMS               │              │
│──────────────────────────────────│              │
│ PK  item_id (UUID)              │              │
│ FK  user_id (UUID) ─────────────────────────────┘
│     category (VARCHAR)           │              │
│     color (VARCHAR)              │              │
│     style (VARCHAR)              │              │
│     season (VARCHAR)             │              │
│     material (VARCHAR)           │              │
│     image_data (BYTEA)           │              │
│     image_embedding (vector)     │              │
│     text_embedding (vector)      │              │
│     semantic_data (JSONB)        │              │
│     created_at (TIMESTAMP)       │              │
│     updated_at (TIMESTAMP)       │              │
└──────────────────────────────────┘              │
         │                                         │
         │                                         │
         │ N:M (via junction table)                │
         │                                         │
         │                                         │
         │      ┌──────────────────────────────────┐
         │      │       OUTFIT_ITEMS               │
         │      │  (JUNCTION TABLE)                │
         │      │──────────────────────────────────│
         └─────►│ FK  outfit_id (UUID)            │◄───┐
                │ FK  item_id (UUID)              │    │
                │     position (INTEGER)           │    │
                │                                  │    │
                │ PK: (outfit_id, item_id)        │    │
                └──────────────────────────────────┘    │
                                                        │
                                                        │
         ┌──────────────────────────────────┐          │
         │          OUTFITS                 │          │
         │──────────────────────────────────│          │
         │ PK  outfit_id (UUID)            │──────────┘
         │ FK  user_id (UUID) ──────────────────────────┐
         │     score (DECIMAL)             │             │
         │     event (VARCHAR)             │             │
         │     reasoning (TEXT)            │             │
         │     context (JSONB)             │             │
         │     preview_image (BYTEA)       │             │
         │     created_at (TIMESTAMP)      │             │
         └──────────────────────────────────┘             │
                  │                                       │
                  │ N:1                                   │
                  └───────────────────────────────────────┘
```

---

## Table Relationships Explained

### 1. **USERS** (Parent Table)
- **Primary Key:** `user_id` (UUID)
- **Purpose:** Stores user profiles and style preferences
- **Relationships:**
  - **1:N** with `closet_items` (one user owns many clothing items)
  - **1:N** with `outfits` (one user creates many outfits)
- **Key Fields:**
  - `style_preferences`: JSONB storing style choices (minimalist, casual, etc.)
  - `color_preferences`: JSONB storing color preferences

### 2. **CLOSET_ITEMS** (Child of Users)
- **Primary Key:** `item_id` (UUID)
- **Foreign Key:** `user_id` → `users.user_id` (CASCADE DELETE)
- **Purpose:** Individual clothing items in a user's closet
- **Relationships:**
  - **N:1** with `users` (many items belong to one user)
  - **N:M** with `outfits` (items can be in multiple outfits)
- **Key Fields:**
  - `category`: e.g., "upper_clothes", "pants", "shoes"
  - `image_data`: BYTEA storing actual image cutout (JPG/PNG)
  - `image_embedding`: vector(512) for FashionCLIP image similarity search
  - `text_embedding`: vector(512) for text-based semantic search
  - `semantic_data`: JSONB with detailed metadata (brand, fit, description)

### 3. **OUTFITS** (Child of Users)
- **Primary Key:** `outfit_id` (UUID)
- **Foreign Key:** `user_id` → `users.user_id` (CASCADE DELETE)
- **Purpose:** Outfit combinations with AI scoring and recommendations
- **Relationships:**
  - **N:1** with `users` (many outfits belong to one user)
  - **N:M** with `closet_items` (outfits contain multiple items)
- **Key Fields:**
  - `score`: 0-10 rating of outfit quality
  - `event`: Occasion (e.g., "Business Meeting", "Casual Hangout")
  - `reasoning`: AI explanation of why the outfit works
  - `context`: JSONB with weather, formality, time of day
  - `preview_image`: BYTEA storing composite preview image (PNG, ~50-100KB)

### 4. **OUTFIT_ITEMS** (Junction Table)
- **Composite Primary Key:** `(outfit_id, item_id)`
- **Foreign Keys:**
  - `outfit_id` → `outfits.outfit_id` (CASCADE DELETE)
  - `item_id` → `closet_items.item_id` (CASCADE DELETE)
- **Purpose:** Many-to-many relationship between outfits and items
- **Key Fields:**
  - `position`: Integer to maintain order (top, bottom, shoes, etc.)

---

## Cascade Behavior

```
DELETE USER
    ↓
    ├─► Deletes all CLOSET_ITEMS (owned by user)
    │       ↓
    │       └─► Deletes all OUTFIT_ITEMS (referencing those items)
    │
    └─► Deletes all OUTFITS (created by user)
            ↓
            └─► Deletes all OUTFIT_ITEMS (in those outfits)
```

**Key Points:**
- Deleting a user automatically removes all their items, outfits, and associations
- Deleting an item removes it from all outfits (via junction table)
- Deleting an outfit removes all item associations

---

## Example Data Flow

### Creating an Outfit:
```
1. User "Alice" exists in USERS table
   └─► user_id: a1b2c3d4-...

2. Alice has items in CLOSET_ITEMS:
   ├─► White Shirt (item_id: e5f6g7h8-...)
   └─► Navy Pants (item_id: i9j0k1l2-...)

3. Create outfit in OUTFITS:
   └─► outfit_id: m3n4o5p6-...
       score: 9.2
       event: "Business Meeting"

4. Link items via OUTFIT_ITEMS junction:
   ├─► (outfit_id: m3n4o5p6, item_id: e5f6g7h8, position: 1)
   └─► (outfit_id: m3n4o5p6, item_id: i9j0k1l2, position: 2)
```

---

## Database Performance Features

### Indexes:
- `idx_closet_user_id`: Fast lookups of user's items
- `idx_closet_category`: Filter by clothing category
- `idx_closet_color`: Filter by color
- `idx_closet_style`: Filter by style
- `idx_outfit_user_id`: Fast outfit history queries
- `idx_outfit_score`: Find highest-rated outfits
- `idx_outfit_created`: Chronological outfit ordering
- `idx_outfit_items_outfit`: Quick item lookups in outfits
- `idx_outfit_items_item`: Find which outfits contain an item

### Triggers:
- `update_updated_at_column()`: Automatically updates `updated_at` timestamp on users and closet_items tables

---

## JSONB Field Examples

### users.style_preferences
```json
{
  "styles": ["minimalist", "casual", "professional"],
  "preferred_colors": ["black", "white", "navy", "beige"]
}
```

### closet_items.semantic_data
```json
{
  "description": "Classic white button-down shirt",
  "brand": "Everlane",
  "fit": "slim",
  "sleeve_length": "long",
  "condition": "excellent",
  "times_worn": 15
}
```

### outfits.context
```json
{
  "weather": "mild",
  "formality": "formal",
  "time_of_day": "morning",
  "season": "spring"
}
```

---

## Query Examples

### Get all items in a user's closet:
```sql
SELECT * FROM closet_items WHERE user_id = 'a1b2c3d4-...';
```

### Get outfit with full item details:
```sql
SELECT o.*, 
       json_agg(ci.*) as items
FROM outfits o
JOIN outfit_items oi ON o.outfit_id = oi.outfit_id
JOIN closet_items ci ON oi.item_id = ci.item_id
WHERE o.outfit_id = 'm3n4o5p6-...'
GROUP BY o.outfit_id;
```

### Find which outfits contain a specific item:
```sql
SELECT o.*
FROM outfits o
JOIN outfit_items oi ON o.outfit_id = oi.outfit_id
WHERE oi.item_id = 'e5f6g7h8-...';
```

### Find similar items using vector similarity:
```sql
SELECT item_id, category, color,
       1 - (image_embedding <=> '[0.1, 0.2, ...]'::vector) as similarity
FROM closet_items
WHERE user_id = 'user-id'
  AND image_embedding IS NOT NULL
ORDER BY image_embedding <=> '[0.1, 0.2, ...]'::vector
LIMIT 10;
```

---

## Vector Storage Details

### pgvector Extension
The database uses **pgvector** extension for efficient vector operations:
- **Dimension**: 512 (FashionCLIP embedding size)
- **Distance metric**: Cosine similarity (`<=>` operator)
- **Storage**: ~2 KB per embedding (512 floats × 4 bytes)

### Image Data Storage
- **Format**: BYTEA (binary data)
- **Item Images**: Typically 15-30 KB per item (compressed JPG)
- **Outfit Previews**: 50-100 KB per outfit (PNG composite)
- **Retrieval**: Direct from database, no filesystem lookups needed

### Typical Data Sizes:
| Items/Outfits | Item Images | Outfit Previews | Embeddings | Total |
|---------------|-------------|-----------------|-----------|-------|
| 100/20        | 1.5-3 MB    | 1-2 MB          | 200 KB    | ~3-5 MB |
| 1,000/200     | 15-30 MB    | 10-20 MB        | 2 MB      | ~27-52 MB |
| 10,000/2000   | 150-300 MB  | 100-200 MB      | 20 MB     | ~270-520 MB |

### Python Usage Examples:

**Store item with image and embedding:**
```python
import numpy as np

# Load image
with open('shirt.jpg', 'rb') as f:
    image_bytes = f.read()

# Load embedding
embedding = np.load('shirt_embedding.npy')

# Store in database
db.add_item(
    user_id=user_id,
    category="upper_clothes",
    image_data=image_bytes,
    image_embedding=embedding.tolist(),
    ...
)
```

**Retrieve image:**
```python
image_bytes = db.get_item_image(item_id)
# Can save to file or send directly to frontend
```

**Search similar items:**
```python
query_embedding = get_embedding_from_image(query_image)
similar_items = db.search_similar_items(
    user_id=user_id,
    query_embedding=query_embedding,
    category="upper_clothes",
    limit=10
)
```

---

## Summary

This schema enables:
✅ Multi-user support with isolated closets  
✅ Rich metadata storage (JSONB for flexibility)  
✅ Complex outfit tracking with scoring  
✅ **Direct image storage** in database (BYTEA)  
✅ **Fast similarity search** via pgvector embeddings (512-dim)  
✅ **Dual embedding support** (image + text for hybrid search)  
✅ Cascade deletes for data integrity  
✅ Optimized queries with strategic indexes  
✅ Audit trail with timestamps  
