# Mira Architecture Documentation

> **AI-Powered Fashion Assistant Platform**
>
> Complete technical documentation covering system architecture, component breakdown, data flows, and implementation details.

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Architecture Overview](#2-system-architecture-overview)
3. [Backend Architecture](#3-backend-architecture)
4. [Frontend Architecture](#4-frontend-architecture)
5. [Database Design](#5-database-design)
6. [Live Fashion Agent (Voice AI)](#6-live-fashion-agent-voice-ai)
7. [Voice Platform Alternatives](#7-voice-platform-alternatives)
8. [Ingestion Pipeline](#8-ingestion-pipeline)
9. [AI/ML Pipeline](#9-aiml-pipeline)
10. [API Reference](#10-api-reference)
11. [Security & Authentication](#11-security--authentication)
12. [Performance Characteristics](#12-performance-characteristics)
13. [Deployment Architecture](#13-deployment-architecture)

---

## 1. Executive Summary

### What is Mira?

Mira is an AI-powered fashion assistant that helps users manage their digital wardrobe and receive personalized outfit recommendations. The platform combines computer vision, natural language processing, and voice AI to create an intuitive fashion companion.

### Core Capabilities

| Feature | Description |
|---------|-------------|
| **Digital Wardrobe** | Photograph clothing items; AI extracts and catalogs them automatically |
| **Outfit Generation** | AI suggests complete outfits based on occasion, weather, and personal style |
| **Voice Assistant** | Conversational AI for hands-free fashion advice |
| **Style Analysis** | GPT-4V powered outfit scoring and improvement suggestions |
| **Visual Search** | Find similar items using 512-dimensional fashion embeddings |

### Technology Stack

```
Frontend:     Expo SDK 54 | React Native 0.81 | TypeScript | NativeWind
Backend:      FastAPI | Python 3.10+ | Uvicorn
Database:     PostgreSQL 13+ | pgvector extension
AI/ML:        GPT-4V | FashionCLIP | SegFormer B2 | CLIPSeg
Voice:        LiveKit | Deepgram STT | OpenAI TTS | Silero VAD
```

---

## 2. System Architecture Overview

### High-Level Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              MIRA PLATFORM                                   │
└─────────────────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────────────┐
│                           MOBILE APP (iOS)                                   │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │  Expo SDK 54 + React Native 0.81 + TypeScript + NativeWind              │ │
│  ├───────────────┬───────────────┬───────────────┬────────────────────────┤ │
│  │  LiveScreen   │  ClosetScreen │ OutfitLabScreen│    ProfileScreen      │ │
│  │  (Voice AI)   │  (Wardrobe)   │  (Generation)  │    (Settings)         │ │
│  └───────┬───────┴───────┬───────┴───────┬───────┴──────────┬─────────────┘ │
│          │               │               │                  │               │
│          │ WebRTC        │ REST API      │ REST API         │ REST API      │
└──────────┼───────────────┼───────────────┼──────────────────┼───────────────┘
           │               │               │                  │
           ▼               ▼               ▼                  ▼
┌──────────────────┐  ┌─────────────────────────────────────────────────────────┐
│  LIVEKIT CLOUD   │  │                 FASTAPI BACKEND (Port 8000)             │
│                  │  │  ┌───────────────────────────────────────────────────┐  │
│  ┌────────────┐  │  │  │                    API ROUTES                     │  │
│  │Voice Agent │◄─┼──┼─►│  /auth  /closet  /outfits  /conversation  /livekit│  │
│  │(agent.py)  │  │  │  └───────────────────────────┬───────────────────────┘  │
│  └──────┬─────┘  │  │                              │                          │
│         │        │  │  ┌───────────────────────────▼───────────────────────┐  │
│    ┌────▼────┐   │  │  │              MIRA CONTROLLER                      │  │
│    │Deepgram │   │  │  │   Intent Classification → Handler Routing         │  │
│    │  STT    │   │  │  │   Session State → Response Formatting             │  │
│    └─────────┘   │  │  └───────────────────────────┬───────────────────────┘  │
│    ┌─────────┐   │  │                              │                          │
│    │ OpenAI  │   │  │  ┌───────────────────────────▼───────────────────────┐  │
│    │  TTS    │   │  │  │               METHODS LAYER                       │  │
│    └─────────┘   │  │  │  generation.py  rating.py  retrieval.py           │  │
│    ┌─────────┐   │  │  │  visualization.py  outfit_preview.py              │  │
│    │ Silero  │   │  │  └───────────────────────────┬───────────────────────┘  │
│    │  VAD    │   │  │                              │                          │
│    └─────────┘   │  │  ┌───────────────────────────▼───────────────────────┐  │
└──────────────────┘  │  │                  SERVICES                          │  │
                      │  │  ┌─────────────────┐  ┌─────────────────────────┐  │  │
                      │  │  │  Computer Vision│  │      LLM Services       │  │  │
                      │  │  │  • SegFormer B2 │  │  • OpenAI GPT-4V        │  │  │
                      │  │  │  • CLIPSeg      │  │  • Semantic Analysis    │  │  │
                      │  │  │  • FashionCLIP  │  │  • Outfit Scoring       │  │  │
                      │  │  └─────────────────┘  └─────────────────────────┘  │  │
                      │  └───────────────────────────────────────────────────────┘
                      └───────────────────────────────────────────────────────────┘
                                               │
                                               ▼
                      ┌───────────────────────────────────────────────────────────┐
                      │                POSTGRESQL + PGVECTOR                      │
                      │  ┌────────────────────────────────────────────────────┐   │
                      │  │  users │ closet_items │ outfits │ outfit_items     │   │
                      │  │  512-dim FashionCLIP embeddings (vector type)       │   │
                      │  │  JSONB semantic_data for flexible metadata          │   │
                      │  └────────────────────────────────────────────────────┘   │
                      └───────────────────────────────────────────────────────────┘
```

### Data Flow Summary

| Flow | Path | Protocol |
|------|------|----------|
| Voice Conversation | App → LiveKit → Agent → Backend → Agent → App | WebRTC + REST |
| Add Clothing Item | App → Backend → CV Pipeline → Database → App | REST + JSON |
| Generate Outfit | App → Backend → Vector Search + GPT-4V → App | REST + JSON |
| User Authentication | App → Backend → JWT Token → App | REST + JWT |

---

## 3. Backend Architecture

### Directory Structure

```
backend/
├── api/                          # FastAPI Application Layer
│   ├── main.py                   # App initialization, CORS, middleware
│   ├── auth.py                   # JWT utilities, password hashing
│   ├── schemas.py                # Pydantic request/response models
│   ├── models.py                 # Database ORM models
│   └── routes/                   # API Endpoints
│       ├── auth.py               # Authentication routes
│       ├── closet.py             # Wardrobe management
│       ├── outfits.py            # Outfit operations
│       ├── conversation.py       # Chat history
│       ├── user.py               # Profile management
│       ├── pinterest.py          # Pinterest integration
│       └── livekit.py            # Voice token generation
│
├── controller/                   # Orchestration Layer
│   ├── mira_controller.py        # Main request orchestration
│   ├── intent_classifier.py      # User intent detection
│   ├── response_formatter.py     # Natural language formatting
│   ├── response_combiner.py      # Multi-response combination
│   └── session_state.py          # Conversation context management
│
├── methods/                      # Business Logic Layer
│   ├── generation.py             # Outfit generation algorithm (~2000 lines)
│   ├── rating.py                 # Hybrid scoring system (~800 lines)
│   ├── retrieval.py              # Vector search + filtering (~450 lines)
│   ├── visualization.py          # Composite image generation
│   └── outfit_preview.py         # Image composition utilities
│
├── services/                     # External Services Layer
│   ├── computer_vision/
│   │   ├── clothing_segmentor.py # SegFormer B2 implementation
│   │   ├── clipseg_segmentor.py  # CLIPSeg implementation
│   │   ├── fashion_clip.py       # Embedding generation
│   │   ├── color_analysis.py     # Color extraction
│   │   └── person_detector.py    # Person detection
│   ├── llm/
│   │   └── openai_client.py      # GPT-4V integration
│   ├── storage/
│   │   ├── closet_db.py          # PostgreSQL operations
│   │   ├── schema.sql            # Database schema
│   │   └── admin.py              # Admin utilities
│   └── pinterest/                # Pinterest OAuth & sync
│
├── utils/                        # Helper Functions
│   └── config.py                 # Configuration loader
│
├── scripts/                      # Database Scripts
│   └── schema.sql                # Schema initialization
│
└── tests/                        # Test Suite
    └── ...
```

### Layer Responsibilities

#### API Layer (`api/`)
- HTTP request handling and validation
- JWT authentication middleware
- Request/response serialization via Pydantic
- CORS configuration
- Error handling and HTTP status codes

#### Controller Layer (`controller/`)
- User intent classification from natural language
- Request routing to appropriate handlers
- Session state management (15-minute timeout)
- Response formatting for conversational output
- Duplicate request prevention (5-second window)

#### Methods Layer (`methods/`)
- Core business logic implementation
- Outfit generation algorithm with structural rules
- Hybrid scoring (30% rules + 70% GPT-4V)
- Vector similarity search with filtering
- Outfit visualization composition

#### Services Layer (`services/`)
- External API integrations (OpenAI, Pinterest)
- Computer vision model inference
- Database operations with connection pooling
- Embedding generation and storage

### Request Processing Flow

```
HTTP Request
     │
     ▼
┌──────────────────┐
│  FastAPI Route   │  ← JWT validation, Pydantic parsing
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ MiraController   │  ← Intent classification, session management
│                  │
│ ┌──────────────┐ │
│ │ classify()   │ │  → Determine user intent
│ └──────┬───────┘ │
│        │         │
│ ┌──────▼───────┐ │
│ │ route()      │ │  → Call appropriate handler
│ └──────┬───────┘ │
│        │         │
│ ┌──────▼───────┐ │
│ │ format()     │ │  → Natural language response
│ └──────────────┘ │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Methods Layer   │  ← Business logic execution
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Services Layer  │  ← External integrations
└──────────────────┘
```

### Key Files Reference

| File | Lines | Purpose |
|------|-------|---------|
| `api/main.py` | ~210 | FastAPI app setup, middleware |
| `api/schemas.py` | ~620 | Pydantic models |
| `api/routes/closet.py` | ~1063 | Wardrobe CRUD operations |
| `api/routes/outfits.py` | ~1138 | Outfit generation/rating |
| `controller/mira_controller.py` | ~3384 | Main orchestration |
| `methods/generation.py` | ~4234 | Outfit generation algorithm |
| `methods/rating.py` | ~834 | Hybrid scoring system |
| `services/llm/openai_client.py` | ~500 | GPT-4V integration |

---

## 4. Frontend Architecture

### Directory Structure

```
frontend/
├── app.json                      # Expo configuration
├── package.json                  # Dependencies (64 packages)
├── tsconfig.json                 # TypeScript configuration
├── eas.json                      # EAS build profiles
│
└── src/
    ├── index.ts                  # Main exports
    │
    ├── navigation/
    │   └── RootNavigator.tsx     # Tab + stack navigation
    │
    ├── screens/
    │   ├── LiveScreen.tsx        # Voice AI interface (27.8 KB)
    │   ├── ClosetScreen.tsx      # Wardrobe management (39.1 KB)
    │   ├── OutfitLabScreen.tsx   # Outfit generation (56.4 KB)
    │   ├── ProfileScreen.tsx     # User settings (25.6 KB)
    │   ├── OnboardingScreen.tsx  # First-time setup (26.2 KB)
    │   └── index.ts
    │
    ├── components/
    │   ├── MiraOrb.tsx           # Animated voice orb
    │   ├── Sidebar.tsx           # Navigation sidebar
    │   └── ui/                   # Base UI components
    │       ├── Button.tsx
    │       ├── Card.tsx
    │       ├── Dialog.tsx
    │       ├── Input.tsx
    │       └── Switch.tsx
    │
    ├── contexts/
    │   ├── AuthContext.tsx       # Auth state management
    │   └── index.ts
    │
    ├── hooks/
    │   ├── useLiveKit.ts         # LiveKit connection
    │   └── useVoiceActivation.ts # Voice recognition
    │
    ├── services/
    │   ├── api/
    │   │   ├── client.ts         # Axios HTTP client
    │   │   ├── config.ts         # API configuration
    │   │   ├── types.ts          # TypeScript interfaces
    │   │   ├── auth.service.ts
    │   │   ├── closet.service.ts
    │   │   ├── outfit.service.ts
    │   │   ├── pinterest.service.ts
    │   │   └── user.service.ts
    │   └── livekit/
    │       └── index.ts          # LiveKit integration
    │
    ├── theme/
    │   ├── ThemeContext.tsx      # Theme provider
    │   └── colors.ts             # Color palette
    │
    ├── types/
    │   └── navigation.ts         # Navigation types
    │
    └── utils/
        ├── cn.ts                 # Tailwind class merging
        └── nativewind.ts         # NativeWind setup
```

### Navigation Structure

```
┌─────────────────────────────────────────────────────────────────┐
│                      ROOT NAVIGATOR                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                   STACK NAVIGATOR                        │   │
│  │                                                          │   │
│  │  OnboardingScreen ──────► MainNavigator                 │   │
│  │  (first-time users)       (authenticated)               │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              BOTTOM TAB NAVIGATOR                        │   │
│  │                                                          │   │
│  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌─────────┐       │   │
│  │  │  Live   │ │ Closet  │ │ Outfit  │ │ Profile │       │   │
│  │  │  (AI)   │ │         │ │   Lab   │ │         │       │   │
│  │  └─────────┘ └─────────┘ └─────────┘ └─────────┘       │   │
│  │                                                          │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

### Screen Responsibilities

| Screen | File Size | Primary Functions |
|--------|-----------|-------------------|
| **LiveScreen** | 27.8 KB | Voice conversation with Mira, MiraOrb animation, real-time transcription |
| **ClosetScreen** | 39.1 KB | Browse/filter wardrobe, add items via camera, favorite management |
| **OutfitLabScreen** | 56.4 KB | Generate outfits, rate combinations, schedule outfits, visualize |
| **ProfileScreen** | 25.6 KB | Style preferences, account settings, usage statistics |
| **OnboardingScreen** | 26.2 KB | Initial style profile setup, preference collection |

### Key Dependencies

| Category | Packages |
|----------|----------|
| Navigation | `@react-navigation/bottom-tabs`, `@react-navigation/native-stack` |
| LiveKit | `@livekit/react-native`, `@livekit/components-react`, `livekit-client` |
| UI/Styling | `nativewind`, `lucide-react-native`, `expo-linear-gradient` |
| Media | `expo-camera`, `expo-image-picker`, `expo-av`, `expo-speech` |
| Storage | `@react-native-async-storage/async-storage` |
| HTTP | `axios` |

---

## 5. Database Design

### Entity Relationship Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           DATABASE SCHEMA                                    │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  ┌─────────────────┐          ┌─────────────────────┐                      │
│  │     users       │          │    closet_items     │                      │
│  ├─────────────────┤          ├─────────────────────┤                      │
│  │ user_id (PK)    │◄────────┐│ item_id (PK)        │                      │
│  │ name            │         ││ user_id (FK)        │──────┐               │
│  │ email (UNIQUE)  │         │├─────────────────────┤      │               │
│  │ password_hash   │         ││ category            │      │               │
│  │ avatar          │         ││ color, style        │      │               │
│  │ preferences     │ JSONB   ││ season, material    │      │               │
│  │ created_at      │         │├─────────────────────┤      │               │
│  │ updated_at      │         ││ image_data (PNG)    │ BYTEA│               │
│  └─────────────────┘         ││ display_image_data  │ BYTEA│               │
│           │                  │├─────────────────────┤      │               │
│           │                  ││ image_embedding     │ v512 │               │
│  ┌────────▼────────┐         ││ text_embedding      │ v512 │               │
│  │    outfits      │         │├─────────────────────┤      │               │
│  ├─────────────────┤         ││ semantic_data       │ JSONB│               │
│  │ outfit_id (PK)  │         ││ wear_count          │      │               │
│  │ user_id (FK)    │─────────┘│ is_favorite         │      │               │
│  │ name            │          │ created_at          │      │               │
│  │ score (0-10)    │          └─────────────────────┘      │               │
│  │ rating (1-5)    │                    │                  │               │
│  │ event, season   │                    │                  │               │
│  │ context (JSONB) │          ┌─────────▼─────────┐        │               │
│  │ reasoning       │          │   outfit_items    │        │               │
│  │ preview_image   │          ├───────────────────┤        │               │
│  │ tags[]          │          │ outfit_id (FK)    │────────┤               │
│  │ wear_count      │          │ item_id (FK)      │────────┘               │
│  │ is_favorite     │          │ position          │                        │
│  └────────┬────────┘          └───────────────────┘                        │
│           │                                                                │
│  ┌────────▼────────┐          ┌───────────────────┐                        │
│  │scheduled_outfits│          │  conversations    │                        │
│  ├─────────────────┤          ├───────────────────┤                        │
│  │ schedule_id(PK) │          │ conversation_id   │                        │
│  │ user_id (FK)    │          │ user_id (FK)      │                        │
│  │ outfit_id (FK)  │          │ context (JSONB)   │                        │
│  │ scheduled_date  │          │ started_at        │                        │
│  │ occasion        │          │ ended_at          │                        │
│  └─────────────────┘          └───────────────────┘                        │
│                                                                            │
│  ┌─────────────────┐          ┌───────────────────┐                        │
│  │ refresh_tokens  │          │password_reset_tkns│                        │
│  ├─────────────────┤          ├───────────────────┤                        │
│  │ token_id (PK)   │          │ token_id (PK)     │                        │
│  │ user_id (FK)    │          │ user_id (FK)      │                        │
│  │ token_hash      │          │ token_hash        │                        │
│  │ expires_at      │          │ expires_at        │                        │
│  │ revoked         │          │ used              │                        │
│  └─────────────────┘          └───────────────────┘                        │
│                                                                            │
└────────────────────────────────────────────────────────────────────────────┘
```

### Core Tables

#### `users`
```sql
CREATE TABLE users (
    user_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    avatar BYTEA,
    preferences JSONB DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_users_email ON users(email);
```

#### `closet_items`
```sql
CREATE TABLE closet_items (
    item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    -- Basic attributes
    name VARCHAR(255),
    category VARCHAR(50) NOT NULL,      -- upper_clothes, pants, dress, etc.
    subcategory VARCHAR(100),
    color VARCHAR(50),
    style VARCHAR(50),
    season VARCHAR(20),
    material VARCHAR(100),
    brand VARCHAR(100),
    size VARCHAR(20),

    -- Image storage
    image_data BYTEA,                   -- PNG with transparency (backend)
    display_image_data BYTEA,           -- JPG with bokeh effect (frontend)

    -- ML embeddings (512-dimensional)
    image_embedding vector(512),        -- FashionCLIP image embedding
    text_embedding vector(512),         -- FashionCLIP text embedding

    -- Rich metadata from CV pipeline
    semantic_data JSONB,

    -- Usage tracking
    purchase_date DATE,
    purchase_price DECIMAL(10, 2),
    wear_count INTEGER DEFAULT 0,
    last_worn_date DATE,
    is_favorite BOOLEAN DEFAULT FALSE,

    -- Timestamps
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_closet_items_user ON closet_items(user_id);
CREATE INDEX idx_closet_items_category ON closet_items(category);
```

#### `outfits`
```sql
CREATE TABLE outfits (
    outfit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    name VARCHAR(255),
    score DECIMAL(3, 1),                -- AI score 0-10
    rating INTEGER CHECK (rating >= 1 AND rating <= 5),  -- User rating

    -- Context
    event VARCHAR(100),
    season VARCHAR(20),
    weather VARCHAR(50),
    context JSONB,
    reasoning TEXT,                     -- AI explanation

    -- Visual
    preview_image BYTEA,
    tags TEXT[],

    -- Usage
    wear_count INTEGER DEFAULT 0,
    is_generated BOOLEAN DEFAULT TRUE,
    is_favorite BOOLEAN DEFAULT FALSE,

    -- Timestamps
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

#### `outfit_items` (Junction Table)
```sql
CREATE TABLE outfit_items (
    outfit_id UUID REFERENCES outfits(outfit_id) ON DELETE CASCADE,
    item_id UUID REFERENCES closet_items(item_id) ON DELETE CASCADE,
    position INTEGER,                   -- Order in outfit
    PRIMARY KEY (outfit_id, item_id)
);
```

### Vector Search Queries

```sql
-- Find similar items by image embedding
SELECT
    item_id,
    name,
    category,
    1 - (image_embedding <=> $1) AS similarity
FROM closet_items
WHERE user_id = $2
ORDER BY image_embedding <=> $1
LIMIT 10;

-- Find items matching text description
SELECT
    item_id,
    name,
    category,
    1 - (text_embedding <=> $1) AS similarity
FROM closet_items
WHERE user_id = $2
  AND category = $3
ORDER BY text_embedding <=> $1
LIMIT 5;

-- Hybrid search (image + text)
SELECT
    item_id,
    name,
    (0.7 * (1 - image_embedding <=> $1) +
     0.3 * (1 - text_embedding <=> $2)) AS combined_similarity
FROM closet_items
WHERE user_id = $3
ORDER BY combined_similarity DESC
LIMIT 10;
```

### Semantic Data Schema (JSONB)

```json
{
  "type": "hoodie",
  "primary_color": "grey",
  "secondary_color": null,
  "pattern": null,
  "material": "cotton blend",
  "occasions": ["casual", "weekend"],
  "seasons": ["fall", "winter"],
  "tags": ["comfortable", "streetwear"],
  "description": "cozy grey hoodie with kangaroo pocket",
  "formality": 3,
  "vibes": ["casual", "comfortable", "relaxed"]
}
```

---

## 6. Live Fashion Agent (Voice AI)

### Architecture Overview

The Live Fashion Agent enables conversational interactions with Mira through voice. Users can ask for outfit suggestions, rate what they're wearing, and get fashion advice hands-free.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                      LIVEKIT VOICE AGENT ARCHITECTURE                        │
└─────────────────────────────────────────────────────────────────────────────┘

┌──────────────────┐    WebRTC     ┌──────────────────┐
│   iOS App        │◄─────────────►│  LiveKit Cloud   │
│                  │               │                  │
│  ┌────────────┐  │               │  ┌────────────┐  │
│  │ MiraOrb UI │  │  Audio/Video  │  │  Room      │  │
│  │            │◄─┼───────────────┼─►│  Manager   │  │
│  └────────────┘  │               │  └──────┬─────┘  │
│                  │               │         │        │
│  ┌────────────┐  │               │         │        │
│  │ LiveKit    │  │  Data Channel │         │        │
│  │ SDK        │◄─┼───────────────┼─────────┤        │
│  └────────────┘  │               │         │        │
└──────────────────┘               └─────────┼────────┘
                                             │
                                             ▼
                              ┌──────────────────────────┐
                              │    agent.py (Worker)     │
                              │                          │
                              │  ┌────────────────────┐  │
                              │  │ Audio Pipeline     │  │
                              │  │ ──────────────────│  │
                              │  │ Remote Audio      │  │
                              │  │      ↓            │  │
                              │  │ Silero VAD        │  │
                              │  │      ↓            │  │
                              │  │ Deepgram STT      │  │
                              │  │      ↓            │  │
                              │  │ Confidence Filter │  │
                              │  └────────┬───────────┘  │
                              │           │              │
                              │  ┌────────▼───────────┐  │
                              │  │ MiraController     │  │
                              │  │ Intent → Handler   │  │
                              │  └────────┬───────────┘  │
                              │           │              │
                              │  ┌────────▼───────────┐  │
                              │  │ OpenAI TTS         │  │
                              │  │ + Data Channel     │  │
                              │  └────────────────────┘  │
                              └──────────────────────────┘
```

### Component Configuration

#### Voice Activity Detection (Silero VAD)
```python
vad = silero.VAD.load(
    min_speech_duration=0.1,      # 100ms - catch short words ("yes", "no")
    min_silence_duration=0.8,     # 800ms - wait for natural pauses
    prefix_padding_duration=0.4,  # 400ms - capture soft sentence starts
    activation_threshold=0.4,     # Balanced sensitivity
)
```

#### Speech-to-Text (Deepgram)
```python
stt = deepgram.STT(
    model="nova-2",               # Latest Deepgram model
    language="en-US",
    punctuate=True,               # Auto-punctuation
    smart_format=True,            # Format numbers, dates
    interim_results=False,        # Only final transcriptions
)
```

#### Text-to-Speech (OpenAI)
```python
tts = openai.TTS(voice="nova")    # Natural-sounding voice
audio_source = rtc.AudioSource(48000, 1)  # 48kHz mono
```

### Voice Interaction Flow

```
┌─────────────────────────────────────────────────────────────────────┐
│                         AUDIO CAPTURE                                │
│  Remote audio track → 48kHz mono → Rolling 750ms buffer             │
└────────────────────────────────┬────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    VOICE ACTIVITY DETECTION                          │
│                                                                      │
│  Events: START_OF_SPEECH → Begin collecting frames                  │
│          END_OF_SPEECH   → Trigger transcription                    │
│                                                                      │
│  Validation:                                                        │
│    • Duration >= 400ms (reject noise/breaths)                       │
│    • Not during TTS playback (800ms cooldown)                       │
└────────────────────────────────┬────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                   SPEECH-TO-TEXT (Deepgram)                          │
│                                                                      │
│  await stt.recognize(buffer=frames)                                 │
│                                                                      │
│  Validation:                                                        │
│    • Confidence >= 0.8 (reject unclear speech)                      │
│    • Non-empty transcription                                        │
└────────────────────────────────┬────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      MIRA CONTROLLER                                 │
│                                                                      │
│  1. Attach camera frame (if available)                              │
│  2. process_user_request(transcription)                             │
│  3. Intent classification → Handler routing                         │
│  4. Generate response text + optional outfit data                   │
└────────────────────────────────┬────────────────────────────────────┘
                                 │
                    ┌────────────┴────────────┐
                    │                         │
                    ▼                         ▼
┌──────────────────────────┐    ┌──────────────────────────┐
│    TEXT-TO-SPEECH        │    │     DATA CHANNEL         │
│    (OpenAI TTS)          │    │     (Outfit Images)      │
│                          │    │                          │
│  Synthesize response     │    │  • Compress to 500px     │
│  Stream to user          │    │  • JPEG 80% quality      │
│                          │    │  • Include metadata      │
└──────────────────────────┘    └──────────────────────────┘
```

### Supported Intents

| Intent | Description | Example Utterance |
|--------|-------------|-------------------|
| `generate_outfit` | Create new outfit suggestion | "What should I wear to dinner?" |
| `rate_outfit` | Score current outfit | "Rate what I'm wearing" |
| `analyze_outfit` | Detailed outfit analysis | "What do you think of this?" |
| `refine_outfit` | Modify previous suggestion | "Something more casual" |
| `suggest_improvements` | Get styling tips | "How can I improve this?" |
| `find_complementary` | Find matching items | "What goes with this shirt?" |
| `add_to_closet` | Save item to wardrobe | "Add this to my closet" |
| `show_closet` | Browse wardrobe | "Show me my tops" |
| `general_chat` | Fashion conversation | "What's trending this season?" |
| `small_talk` | Greetings/pleasantries | "Hey Mira!" |

### Data Channel Topics

| Topic | Direction | Content |
|-------|-----------|---------|
| `camera_frame` | Client → Agent | Latest camera frame for analysis |
| `add_to_closet` | Client → Agent | Photo upload to add item |
| `add_to_context` | Client → Agent | Reference/inspiration image |
| `visualize_outfit` | Client → Agent | Request outfit visualization |
| `outfit_images` | Agent → Client | Outfit items with images |
| `visualization_result` | Agent → Client | Rendered outfit preview |

### Token Server

The token server generates ephemeral JWT tokens for LiveKit room access:

```python
# Endpoint: POST /get-token
class TokenRequest:
    room_name: str           # e.g., "mira-session-{user_id}"
    participant_identity: str # e.g., "user-{uuid}"

# Returns JWT with grants:
# - room_join: true
# - can_publish: true (audio/video)
# - can_subscribe: true
# - can_publish_data: true
# - Expiry: 6 hours
```

---

## 7. Voice Platform Alternatives

### Current Limitations of LiveKit

| Issue | Impact |
|-------|--------|
| **Vendor lock-in** | Tied to LiveKit Cloud pricing and infrastructure |
| **Complexity** | Full WebRTC stack for primarily voice use case |
| **Cost** | Per-minute pricing accumulates for fashion consultations |
| **Latency** | Additional hop through LiveKit servers |
| **Mobile SDK size** | Adds ~10MB to app bundle |

### Alternative 1: OpenAI Realtime API

```
┌──────────────┐     WebSocket      ┌──────────────────────────────────┐
│   iOS App    │◄──────────────────►│     Your Backend (FastAPI)       │
│              │                    │                                  │
│ ┌──────────┐ │   Audio Streaming  │  ┌────────────────────────────┐  │
│ │ Record   │─┼───────────────────►│  │   WebSocket Handler        │  │
│ │ Playback │◄┼────────────────────│  └─────────────┬──────────────┘  │
│ └──────────┘ │                    │                │                 │
└──────────────┘                    │  ┌─────────────▼──────────────┐  │
                                    │  │  OpenAI Realtime API       │  │
                                    │  │  • Built-in STT + TTS      │  │
                                    │  │  • GPT-4o-mini             │  │
                                    │  │  • Native function calling │  │
                                    │  └─────────────┬──────────────┘  │
                                    │                │                 │
                                    │  ┌─────────────▼──────────────┐  │
                                    │  │  MiraController            │  │
                                    │  └────────────────────────────┘  │
                                    └──────────────────────────────────┘
```

**Advantages:**
- Single API for STT + LLM + TTS (simplified stack)
- Sub-second voice latency
- Native function calling for outfit tools
- No LiveKit Cloud dependency
- Usage-based pricing (tokens, not minutes)
- Smaller client footprint

**Disadvantages:**
- OpenAI vendor lock-in
- Less mature than dedicated voice platforms
- Requires WebSocket connection management

### Alternative 2: Vapi.ai

```
┌──────────────┐       Phone/WebRTC       ┌────────────────────────────┐
│   iOS App    │◄────────────────────────►│        Vapi Cloud          │
│ ┌──────────┐ │                          │  ┌──────────────────────┐  │
│ │ Vapi SDK │ │   Voice Conversation     │  │ Managed Voice Agent  │  │
│ └──────────┘ │                          │  │ • Configurable STT   │  │
└──────────────┘                          │  │ • Multiple LLMs      │  │
                                          │  │ • Tool calling       │  │
      Webhook calls for tools             │  └──────────┬───────────┘  │
                  │                       └─────────────┼──────────────┘
                  ▼                                     │
         ┌────────────────────────────────┐            │
         │     Your Backend (FastAPI)     │◄───────────┘
         │     MiraController             │
         └────────────────────────────────┘
```

**Advantages:**
- Fully managed voice infrastructure
- Swap STT/TTS providers easily
- Built-in conversation memory
- Phone number support
- Analytics and logging

**Disadvantages:**
- Per-minute pricing (~$0.05-0.15/min)
- Less control over voice pipeline
- Webhook latency for tool calls

### Alternative 3: AWS Native (Transcribe + Bedrock + Polly)

```
┌──────────────┐                          ┌────────────────────────────┐
│   iOS App    │   WebSocket              │         AWS Cloud          │
│ ┌──────────┐ │◄────────────────────────►│  API Gateway WebSocket     │
│ │ Record   │ │                          │           │                │
│ │ Playback │ │                          │           ▼                │
│ └──────────┘ │                          │  ┌────────────────────┐    │
└──────────────┘                          │  │   Lambda Handler   │    │
                                          │  └─────────┬──────────┘    │
                                          │            │               │
                         ┌────────────────┴────────────┴───────────┐   │
                         │                                          │   │
              ┌──────────▼──────────┐              ┌────────────────▼──┐
              │ Amazon Transcribe   │              │  Amazon Bedrock   │
              │ (Streaming STT)     │              │  (Claude/Titan)   │
              └─────────────────────┘              └────────────────────┘
                                                            │
              ┌──────────────────────┐              ┌───────▼────────────┐
              │ Amazon Polly         │              │  ECS/Lambda        │
              │ (Neural TTS)         │              │  (MiraController)  │
              └──────────────────────┘              └────────────────────┘
```

**Advantages:**
- Full AWS ecosystem integration
- Massive scale capability
- Pay-per-use pricing
- HIPAA/SOC2 compliance
- Regional deployment

**Disadvantages:**
- Complex setup
- Multiple services to manage
- Higher latency
- Requires DevOps expertise

### Alternative 4: Hume AI (Empathic Voice)

```
┌──────────────┐      WebSocket       ┌────────────────────────────────┐
│   iOS App    │◄────────────────────►│         Hume EVI API           │
│ ┌──────────┐ │   Empathic Voice     │  ┌──────────────────────────┐  │
│ │ Hume SDK │◄┼─────────────────────►│  │  • Emotion detection     │  │
│ └──────────┘ │                      │  │  • Prosody-aware TTS     │  │
└──────────────┘                      │  │  • Tool use support      │  │
         │                            │  └────────────┬─────────────┘  │
         └────────────────────────────┼───────────────┘                │
                                      └────────────────────────────────┘
```

**Advantages:**
- Emotion-aware responses
- Natural prosody and tone
- Built-in tool calling
- Unique differentiator for fashion UX

**Disadvantages:**
- Newer platform
- Limited LLM options
- Premium pricing

### Comparison Matrix

| Criteria | LiveKit | OpenAI Realtime | Vapi.ai | AWS | Hume AI |
|----------|---------|-----------------|---------|-----|---------|
| Setup Complexity | Medium | Low | Low | High | Low |
| Cost at Scale | High | Medium | High | Low | Medium |
| Latency | Good | Excellent | Good | Fair | Good |
| Customization | High | Medium | Medium | High | Low |
| Vendor Lock-in | Medium | High | Medium | High | Medium |
| Voice Quality | Good | Excellent | Excellent | Good | Excellent |
| Tool Calling | Manual | Native | Native | Manual | Native |

### Recommendation

**Short-term:** Migrate to **OpenAI Realtime API**
- Simplest migration path from current architecture
- Best latency for conversational fashion advice
- Native function calling for MiraController methods
- Single vendor for LLM + voice

**Long-term:** Build **Hybrid Architecture**
```
Frontend WebSocket → Your Backend → Route to:
  • OpenAI Realtime (primary voice)
  • Fallback STT/TTS (Deepgram + ElevenLabs)
  • MiraController (business logic)
```

This provides vendor flexibility while maintaining optimal latency.

---

## 8. Ingestion Pipeline

### Complete Flow Diagram

```
STAGE 1: FRONTEND CAPTURE
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  ClosetScreen.tsx                                                    │
│                                                                      │
│  [Camera Button] → ImagePicker                                       │
│                    ├─ Camera: quality 0.95, aspect 4:5              │
│                    └─ Library: quality 0.80                         │
│                                                                      │
│  handleAddItem():                                                    │
│    1. Fetch image URI → ArrayBuffer                                  │
│    2. FileReader → Base64 string                                     │
│    3. closetService.analyzeAndAddItems(base64)                       │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                                    │  POST /closet/items/analyze
                                    │  { "image": "base64..." }
                                    ▼

STAGE 2: API VALIDATION
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  closet.py: analyze_and_add_items()                                  │
│                                                                      │
│  1. Validate base64 format                                           │
│  2. Decode: base64.b64decode(image_base64)                           │
│  3. numpy: np.frombuffer(image_bytes)                                │
│  4. OpenCV: cv2.imdecode(np_arr, cv2.IMREAD_COLOR)                  │
│  5. RGB: cv2.cvtColor(img, cv2.COLOR_BGR2RGB)                       │
│  6. MiraController(user_id).process_frame(frame_rgb)                │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼

STAGE 3: BATCHED LLM ANALYSIS (Single API Call)
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  openai_client.py: analyze_frame_comprehensive()                     │
│                                                                      │
│  Model: gpt-4o (vision)                                              │
│  Temperature: 0.5                                                    │
│  Max tokens: 800                                                     │
│                                                                      │
│  Returns:                                                            │
│  {                                                                   │
│    "image_type": "worn" | "handheld" | "laid_flat",                 │
│    "items_detected": [                                               │
│      {                                                               │
│        "base_type": "hoodie",                                        │
│        "base_category": "upper_clothes",                             │
│        "display_name": "grey cotton hoodie",                         │
│        "color": "grey",                                              │
│        "style": "casual",                                            │
│        "material": "cotton blend",                                   │
│        "formality": 3,                                               │
│        "vibes": ["casual", "comfortable"]                            │
│      }                                                               │
│    ],                                                                │
│    "clipseg_prompt": "grey hoodie being held up"                    │
│  }                                                                   │
│                                                                      │
│  Cost: ~$0.02 per image (60-70% savings vs separate calls)          │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                    ┌───────────────┴───────────────┐
                    │                               │
             image_type:                     image_type:
             "handheld"                      "worn"
                    │                               │
                    ▼                               ▼

STAGE 4A: CLIPSEG PIPELINE           STAGE 4B: SEGFORMER PIPELINE
═══════════════════════════           ════════════════════════════

┌──────────────────────────┐   ┌────────────────────────────────────┐
│ clipseg_segmentor.py     │   │ clothing_segmentor.py              │
│                          │   │                                    │
│ 1. Text-guided segment   │   │ 1. SegFormer B2 inference         │
│    using LLM prompt      │   │    (18-class segmentation)        │
│ 2. Generate binary mask  │   │                                    │
│ 3. Crop using mask       │   │ 2. Extract clothing classes:      │
│ 4. Create RGBA           │   │    - upper_clothes (class 4)      │
│                          │   │    - pants (class 6)              │
│                          │   │    - dress, skirt, etc.           │
│                          │   │                                    │
│                          │   │ 3. Mask refinement:               │
│                          │   │    - Morphology close+open        │
│                          │   │    - Edge dilation                │
│                          │   │    - Gaussian blur                │
│                          │   │                                    │
│                          │   │ 4. Crop with padding              │
│                          │   │ 5. Create RGBA                    │
└──────────────────────────┘   └────────────────────────────────────┘
                    │                               │
                    └───────────────┬───────────────┘
                                    │
                                    ▼

STAGE 5: DISPLAY IMAGE GENERATION
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  Create bokeh blur effect for visual appeal:                         │
│                                                                      │
│  1. Sharp clothing item (subject in focus)                           │
│  2. Distance field from mask edges                                   │
│  3. Variable blur based on distance:                                 │
│     - Near mask: light blur                                          │
│     - Far from mask: medium blur                                     │
│  4. Composite: sharp_item + blurred_background                       │
│  5. Save as 99% quality JPEG                                         │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼

STAGE 6: EMBEDDING GENERATION (FashionCLIP)
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  fashion_clip.py                                                     │
│                                                                      │
│  Model: Marqo/marqo-fashionCLIP (512-dim, fashion-optimized)        │
│                                                                      │
│  IMAGE EMBEDDING:                                                    │
│    1. Load cropped PNG                                               │
│    2. OpenCLIP transforms                                            │
│    3. model.encode_image(normalize=True)                             │
│    4. Output: numpy (512,)                                           │
│                                                                      │
│  TEXT EMBEDDING:                                                     │
│    1. Build description: "grey cotton hoodie, casual style"         │
│    2. Tokenize                                                       │
│    3. model.encode_text(normalize=True)                              │
│    4. Output: numpy (512,)                                           │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼

STAGE 7: DATABASE STORAGE
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  closet_db.py: add_item()                                            │
│                                                                      │
│  INSERT INTO closet_items (                                          │
│    item_id,                    -- UUID                               │
│    user_id,                    -- FK to users                        │
│    name,                       -- "grey cotton hoodie"               │
│    category,                   -- "upper_clothes"                    │
│    color, style, material,     -- From LLM analysis                  │
│    image_data,                 -- PNG (transparent)                  │
│    display_image_data,         -- JPG (bokeh effect)                │
│    image_embedding,            -- vector(512)                        │
│    text_embedding,             -- vector(512)                        │
│    semantic_data               -- JSONB                              │
│  );                                                                  │
└──────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼

STAGE 8: RESPONSE TRANSFORMATION
═══════════════════════════════════════════════════════════════════════

┌──────────────────────────────────────────────────────────────────────┐
│  Database Row → Frontend ClothingItem:                               │
│                                                                      │
│  {                                                                   │
│    "id": "uuid",                                                     │
│    "name": "grey cotton hoodie",                                     │
│    "category": "Tops",           // Mapped from upper_clothes        │
│    "color": "grey",                                                  │
│    "material": "cotton blend",                                       │
│    "imageUrl": "/closet/items/{id}/image",                          │
│    "seasons": ["fall", "winter"],                                    │
│    "tags": ["comfortable", "streetwear"]                             │
│  }                                                                   │
└──────────────────────────────────────────────────────────────────────┘
```

### Performance Metrics

| Stage | Time (CPU) | Time (GPU) |
|-------|------------|------------|
| Image decode & validation | ~50ms | ~50ms |
| Batched LLM analysis | 2-3s | 2-3s |
| SegFormer B2 inference | 8-12s | 2-3s |
| Item extraction & cropping | ~1s | ~1s |
| FashionCLIP embedding | 2-3s | ~500ms |
| Database save | ~100-200ms | ~100-200ms |
| **Total (worn item)** | **~15-20s** | **~7-10s** |

### Cost Analysis

| Approach | API Calls | Cost |
|----------|-----------|------|
| Traditional (separate calls) | 3-4 × GPT-4V | $0.06-0.08/image |
| Batched (current) | 1 × GPT-4V | $0.02/image |
| **Savings** | - | **60-70%** |

### Storage Requirements

| Component | Size |
|-----------|------|
| Backend PNG (transparent) | 50-200 KB |
| Display JPG (bokeh) | 30-100 KB |
| Image embedding | ~2 KB |
| Text embedding | ~2 KB |
| Semantic metadata | ~1-2 KB |
| **Total per item** | **~85-306 KB** |

For 1000 items: ~85-306 MB (compressed)

---

## 9. AI/ML Pipeline

### Model Overview

| Model | Purpose | Dimensions | Source |
|-------|---------|------------|--------|
| **SegFormer B2** | Clothing segmentation (worn items) | 18 classes | HuggingFace |
| **CLIPSeg** | Text-guided segmentation (handheld) | Binary mask | OpenAI CLIP |
| **Marqo-FashionCLIP** | Fashion embeddings | 512-dim | HuggingFace |
| **GPT-4V** | Semantic analysis, scoring | N/A | OpenAI API |

### Segmentation Classes (SegFormer B2)

```
0: Background      6: Pants          12: Skirt
1: Hat             7: Dress          13: Face
2: Hair            8: Belt           14: Left-leg
3: Sunglasses      9: Left-shoe      15: Right-leg
4: Upper-clothes   10: Right-shoe    16: Left-arm
5: Skirt           11: Bag           17: Right-arm
```

### Outfit Generation Algorithm

```
┌─────────────────────────────────────────────────────────────────────┐
│                    OUTFIT GENERATION FLOW                            │
└─────────────────────────────────────────────────────────────────────┘

1. QUERY CLOSET
   ├─ Vector similarity search (image + text embeddings)
   ├─ Filter by: season, formality, occasion
   └─ Retrieve candidate items per category

2. GENERATE CANDIDATES
   ├─ Structural rules:
   │   • Upper + Lower required
   │   • Optional: Outerwear, Shoes, Accessories
   │   • Color harmony constraints
   │   • Formality matching
   └─ Generate 5-10 candidate combinations

3. SCORE CANDIDATES (Hybrid)
   ├─ Structural Score (30%):
   │   • Color compatibility
   │   • Formality alignment
   │   • Seasonal appropriateness
   │   • Style consistency
   │
   └─ GPT-4V Score (70%):
       • Visual composition analysis
       • Fashion trend alignment
       • Occasion suitability
       • Personal style fit

4. RETURN TOP 3
   ├─ Outfit items with images
   ├─ Combined score (0-10)
   └─ Reasoning explanation
```

### Rating System

```python
# Hybrid scoring formula
final_score = (0.30 * structural_score) + (0.70 * gpt4v_score)

# Structural scoring components
structural_score = (
    color_harmony * 0.25 +
    formality_match * 0.25 +
    seasonal_fit * 0.25 +
    style_consistency * 0.25
)

# GPT-4V prompt includes:
# - All item images
# - Occasion context
# - User style preferences
# - Current fashion trends
```

---

## 10. API Reference

### Authentication Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/auth/register` | Create new account |
| POST | `/auth/login` | Authenticate user |
| POST | `/auth/refresh` | Refresh access token |
| POST | `/auth/logout` | Revoke refresh token |

### Closet Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/closet/items` | List user's wardrobe |
| POST | `/closet/items` | Add item manually |
| POST | `/closet/items/analyze` | Add item via AI analysis |
| GET | `/closet/items/{id}` | Get item details |
| PUT | `/closet/items/{id}` | Update item |
| DELETE | `/closet/items/{id}` | Remove item |
| GET | `/closet/items/{id}/image` | Get item image |
| GET | `/closet/summary` | Category breakdown |

### Outfit Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/outfits` | List saved outfits |
| POST | `/outfits/generate` | Generate outfit suggestions |
| POST | `/outfits` | Save outfit |
| GET | `/outfits/{id}` | Get outfit details |
| PUT | `/outfits/{id}` | Update outfit |
| DELETE | `/outfits/{id}` | Delete outfit |
| POST | `/outfits/{id}/rate` | Rate outfit |
| POST | `/outfits/{id}/visualize` | Generate preview |
| GET | `/outfits/scheduled` | Get scheduled outfits |
| POST | `/outfits/schedule` | Schedule outfit |

### Conversation Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/conversations` | List conversations |
| GET | `/conversations/{id}` | Get conversation |
| POST | `/conversations/{id}/messages` | Add message |
| DELETE | `/conversations/{id}` | Delete conversation |

### LiveKit Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/livekit/token` | Generate room token |

---

## 11. Security & Authentication

### JWT Token System

```
┌─────────────────────────────────────────────────────────────────────┐
│                      TOKEN FLOW                                      │
└─────────────────────────────────────────────────────────────────────┘

1. LOGIN
   Client ──POST /auth/login──► Backend
   Backend validates credentials
   Backend ◄── Returns:
     • access_token (30 min expiry)
     • refresh_token (7 day expiry)

2. API REQUESTS
   Client ──Authorization: Bearer {access_token}──► Backend
   Backend validates JWT signature + expiry

3. TOKEN REFRESH
   Client ──POST /auth/refresh + refresh_token──► Backend
   Backend validates refresh token
   Backend ◄── Returns new access_token

4. LOGOUT
   Client ──POST /auth/logout + refresh_token──► Backend
   Backend revokes refresh token in database
```

### Security Measures

| Layer | Protection |
|-------|------------|
| Password Storage | Bcrypt hashing (passlib) |
| Token Signing | JWT with secret key |
| Token Storage | Refresh tokens hashed in DB |
| API Protection | All endpoints except `/auth/*` require valid JWT |
| CORS | Configurable allowed origins |
| Image Upload | Size limits (10MB), format validation |

### Environment Variables

```bash
# Backend (.env)
JWT_SECRET_KEY=<random-256-bit-key>
OPENAI_API_KEY=sk-...
DB_HOST=localhost
DB_PORT=5432
DB_NAME=mira_db
DB_USER=postgres
DB_PASSWORD=<password>
ALLOWED_ORIGINS=*

# Frontend (.env)
EXPO_PUBLIC_API_URL=http://localhost:8000
EXPO_PUBLIC_LIVEKIT_URL=<livekit-url>

# LiveKit (.env)
LIVEKIT_URL=<server-url>
LIVEKIT_API_KEY=<api-key>
LIVEKIT_API_SECRET=<secret>
OPENAI_API_KEY=sk-...
DEEPGRAM_API_KEY=<api-key>
```

---

## 12. Performance Characteristics

### Response Time Benchmarks

| Operation | Target | Current |
|-----------|--------|---------|
| API endpoint (simple) | <100ms | ~50ms |
| JWT validation | <10ms | ~5ms |
| Database query | <50ms | ~20-40ms |
| Vector similarity search | <100ms | ~50-80ms |
| Outfit generation | <10s | 5-8s |
| Item ingestion (CPU) | <25s | 15-20s |
| Item ingestion (GPU) | <12s | 7-10s |
| Voice round-trip | <2s | 1.5-2s |

### Scalability Considerations

| Component | Current Limit | Scaling Strategy |
|-----------|---------------|------------------|
| API Server | Single instance | Horizontal scaling with load balancer |
| Database | Single PostgreSQL | Read replicas, connection pooling |
| CV Models | CPU inference | GPU acceleration, model serving |
| Voice Agent | Single worker | LiveKit auto-scaling (1-5 replicas) |
| File Storage | PostgreSQL BYTEA | Migrate to S3/CloudStorage |

### Resource Usage

| Component | CPU | Memory | Storage |
|-----------|-----|--------|---------|
| FastAPI Backend | 1 core | 1-2 GB | - |
| SegFormer B2 | 1 core | 2-3 GB | 300 MB |
| FashionCLIP | 1 core | 1-2 GB | 600 MB |
| PostgreSQL | 1 core | 1-2 GB | Variable |
| LiveKit Agent | 1 core | 1 GB | - |

---

## 13. Deployment Architecture

### Development Environment

```bash
# Terminal 1: Database
docker start mira-postgres

# Terminal 2: Backend
cd backend && source .venv/bin/activate
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 3: LiveKit Agent
cd livekit && source ../backend/.venv/bin/activate
python agent.py dev

# Terminal 4: Frontend
cd frontend && npx expo start --ios
```

### Production Architecture (Recommended)

```
┌─────────────────────────────────────────────────────────────────────┐
│                    PRODUCTION DEPLOYMENT                             │
└─────────────────────────────────────────────────────────────────────┘

                         ┌─────────────────┐
                         │   CloudFlare    │
                         │   (CDN + WAF)   │
                         └────────┬────────┘
                                  │
                    ┌─────────────┴─────────────┐
                    │                           │
           ┌────────▼────────┐        ┌────────▼────────┐
           │  App Store      │        │  API Gateway    │
           │  (iOS App)      │        │  (AWS/GCP)      │
           └─────────────────┘        └────────┬────────┘
                                               │
                              ┌────────────────┼────────────────┐
                              │                │                │
                     ┌────────▼──────┐ ┌───────▼───────┐ ┌─────▼─────┐
                     │  API Servers  │ │ LiveKit Cloud │ │ ML Service│
                     │  (ECS/GKE)    │ │ (Voice Agent) │ │ (GPU)     │
                     │               │ └───────────────┘ └───────────┘
                     │  • FastAPI    │
                     │  • Auto-scale │
                     └────────┬──────┘
                              │
              ┌───────────────┼───────────────┐
              │               │               │
     ┌────────▼──────┐ ┌──────▼──────┐ ┌─────▼─────┐
     │  PostgreSQL   │ │    Redis    │ │    S3     │
     │  (RDS/Cloud   │ │   (Cache)   │ │  (Images) │
     │   SQL)        │ │             │ │           │
     └───────────────┘ └─────────────┘ └───────────┘
```

### Container Configuration

```yaml
# docker-compose.yml (example)
version: '3.8'
services:
  api:
    build: ./backend
    ports:
      - "8000:8000"
    environment:
      - DB_HOST=postgres
      - OPENAI_API_KEY=${OPENAI_API_KEY}
    depends_on:
      - postgres

  postgres:
    image: pgvector/pgvector:pg15
    environment:
      - POSTGRES_DB=mira_db
      - POSTGRES_USER=postgres
      - POSTGRES_PASSWORD=${DB_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data

  livekit-agent:
    build: ./livekit
    environment:
      - LIVEKIT_URL=${LIVEKIT_URL}
      - LIVEKIT_API_KEY=${LIVEKIT_API_KEY}
      - LIVEKIT_API_SECRET=${LIVEKIT_API_SECRET}

volumes:
  pgdata:
```

---

## Appendix A: Category Mappings

### Internal → Frontend

| Database Category | Frontend Display |
|-------------------|------------------|
| `upper_clothes` | Tops |
| `pants` | Bottoms |
| `skirt` | Bottoms |
| `dress` | Dresses |
| `shoes` | Shoes |
| `accessories` | Accessories |
| `outerwear` | Outerwear |

### Formality Scale

| Level | Description | Examples |
|-------|-------------|----------|
| 1-2 | Very Casual | Loungewear, athleisure |
| 3-4 | Casual | Jeans, t-shirts |
| 5-6 | Smart Casual | Chinos, blouses |
| 7-8 | Business Casual | Dress pants, blazers |
| 9-10 | Formal | Suits, evening wear |

---

## Appendix B: Error Codes

| Code | Description |
|------|-------------|
| 400 | Bad Request - Invalid input |
| 401 | Unauthorized - Missing/invalid token |
| 403 | Forbidden - Insufficient permissions |
| 404 | Not Found - Resource doesn't exist |
| 409 | Conflict - Duplicate resource |
| 422 | Validation Error - Schema mismatch |
| 500 | Internal Error - Server failure |

---

## Appendix C: Changelog

| Version | Date | Changes |
|---------|------|---------|
| 1.0.0 | Initial | MVP release with core features |

---

*Document generated: January 2025*
*Last updated: January 2025*
