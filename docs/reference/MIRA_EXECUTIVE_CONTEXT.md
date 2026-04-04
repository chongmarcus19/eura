# Mira Executive Context Document

> **For Planning & Design LLMs**
> 
> Complete technical context for the Mira AI Fashion Assistant Platform.
> Last Updated: February 3, 2026

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [System Architecture Overview](#2-system-architecture-overview)
3. [Technology Stack](#3-technology-stack)
4. [Backend Architecture](#4-backend-architecture)
5. [Frontend & Mobile Architecture](#5-frontend--mobile-architecture)
6. [Voice Agent (LiveKit)](#6-voice-agent-livekit)
7. [AI/ML Pipeline](#7-aiml-pipeline)
8. [Database Design](#8-database-design)
9. [Key User Flows](#9-key-user-flows)
10. [Current Capabilities (V1)](#10-current-capabilities-v1)
11. [V1.5 Roadmap](#11-v15-roadmap)
12. [Critical Files Reference](#12-critical-files-reference)
13. [Design Patterns & Conventions](#13-design-patterns--conventions)
14. [Integration Points](#14-integration-points)
15. [Known Limitations](#15-known-limitations)

---

## 1. Executive Summary

### What is Mira?

**Mira** is an AI-powered fashion assistant that helps users manage their digital wardrobe and receive personalized outfit recommendations. The platform combines computer vision, natural language processing, and voice AI to create an intuitive fashion companion.

### Core Value Proposition

| Feature | Description |
|---------|-------------|
| **Digital Wardrobe** | Photograph clothing items; AI extracts and catalogs them automatically |
| **Outfit Generation** | AI suggests complete outfits based on occasion, weather, and personal style |
| **Voice Assistant** | Conversational AI (MIRA) for hands-free fashion advice via LiveKit |
| **Style Analysis** | GPT-4V powered outfit scoring and improvement suggestions |
| **Visual Search** | Find similar items using 512-dimensional FashionCLIP embeddings |

### System Modes

1. **Mobile App** - Expo/React Native iOS app for closet browsing, outfit viewing, and wardrobe management
2. **Voice Agent** - LiveKit-powered real-time voice interaction with camera analysis
3. **REST API** - FastAPI backend for all wardrobe and AI operations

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

## 3. Technology Stack

### Complete Stack Reference

| Layer | Technology | Version | Purpose |
|-------|-----------|---------|---------|
| **Frontend** | Expo SDK | 54 | Mobile app framework |
| | React Native | 0.81 | Cross-platform UI |
| | TypeScript | 5.x | Type safety |
| | NativeWind | 4.2.1 | Tailwind CSS for RN |
| | React Navigation | 7.x | Screen navigation |
| | Reanimated | 4.1.1 | Smooth animations |
| **Backend** | FastAPI | Latest | REST API server |
| | Python | 3.10+ | Backend language |
| | Uvicorn | Latest | ASGI server |
| | Pydantic | 2.x | Request/response validation |
| **Database** | PostgreSQL | 14+ | Relational database |
| | pgvector | Latest | Vector similarity search |
| **AI/ML** | GPT-4V (gpt-4-turbo) | Latest | Visual analysis, scoring |
| | FashionCLIP | Marqo | 512-dim embeddings |
| | SegFormer B2 | HuggingFace | Clothing segmentation |
| | CLIPSeg | HuggingFace | Alternative segmentation |
| **Voice** | LiveKit | 2.9 | Real-time communication |
| | Deepgram | Latest | Speech-to-Text |
| | OpenAI TTS | Latest | Text-to-Speech |
| | Silero VAD | Latest | Voice Activity Detection |
| **Auth** | JWT (PyJWT) | Latest | Token-based authentication |

---

## 4. Backend Architecture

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
│       ├── closet.py             # Wardrobe management (~1165 lines)
│       ├── outfits.py            # Outfit operations (~1139 lines)
│       ├── conversation.py       # Chat history
│       ├── user.py               # Profile management
│       ├── pinterest.py          # Pinterest integration
│       ├── livekit.py            # Voice token generation
│       └── photo_grading.py      # Photo quality assessment
│
├── controller/                   # Orchestration Layer (THE BRAIN)
│   ├── mira_controller.py        # Main request orchestration (~3384 lines)
│   ├── intent_classifier.py      # LLM-based user intent detection
│   ├── response_formatter.py     # Data → Natural language conversion
│   ├── response_combiner.py      # Multi-response combination
│   └── session_state.py          # Conversation context management
│
├── methods/                      # Business Logic Layer (CORE ALGORITHMS)
│   ├── generation.py             # Outfit generation algorithm (~4234 lines)
│   ├── rating.py                 # Hybrid scoring system (~835 lines)
│   ├── retrieval.py              # Vector search + filtering (~462 lines)
│   ├── visualization.py          # Mannequin outfit rendering
│   └── outfit_preview.py         # Image composition utilities
│
├── services/                     # External Services Layer
│   ├── computer_vision/
│   │   ├── fashion_clip.py       # FashionCLIP embeddings (sync)
│   │   ├── fashion_clip_async.py # Async FashionCLIP for Pinterest
│   │   ├── clothing_segmentor.py # SegFormer B2 implementation
│   │   ├── clipseg_segmentor.py  # CLIPSeg implementation
│   │   ├── color_analysis.py     # Color tone extraction
│   │   └── person_detector.py    # Person detection (Detectron2)
│   ├── llm/
│   │   ├── openai_client.py      # GPT-4V integration (~488 lines)
│   │   └── prompts/              # Prompt templates
│   ├── storage/
│   │   ├── closet_db.py          # PostgreSQL operations (~659 lines)
│   │   ├── schema.sql            # Database schema (~336 lines)
│   │   └── admin.py              # Admin utilities
│   ├── visualization/            # Gemini-based mannequin rendering
│   └── pinterest/                # Pinterest OAuth & sync
│
├── utils/                        # Helper Functions
│   ├── config.py                 # Configuration loader
│   └── image_utils.py            # Image compression utilities
│
└── scripts/                      # Database Scripts
    └── schema.sql                # Schema initialization
```

### Layer Responsibilities

#### 1. API Layer (`api/`)
- HTTP request handling and validation
- JWT authentication middleware
- Request/response serialization via Pydantic
- CORS configuration
- Error handling and HTTP status codes

#### 2. Controller Layer (`controller/`) - **THE ORCHESTRATOR**
- **Intent Classification**: LLM-based understanding of user requests
- **Request Routing**: Dispatches to appropriate method handlers
- **Session State**: Manages conversation context (15-minute timeout)
- **Response Formatting**: Converts data to natural language
- **Multi-Intent Handling**: Processes complex requests ("rate this AND add to closet")

**Key Design Pattern**: Orchestrator/Coordinator with Strategy Pattern for intent handlers

```
User Input → classify_intents() → [Intent objects]
          → _execute_handler() for each → Method calls
          → format_*_response() → Natural language
          → combine_responses() → Single coherent response
          → SessionState.add_to_history()
```

#### 3. Methods Layer (`methods/`) - **CORE BUSINESS LOGIC**
- **generation.py**: Outfit creation algorithm with structural rules
- **rating.py**: Hybrid scoring (30% rules + 70% GPT-4V)
- **retrieval.py**: Vector similarity search with filtering
- **visualization.py**: Mannequin outfit composition

#### 4. Services Layer (`services/`) - **EXTERNAL INTEGRATIONS**
- **computer_vision/**: FashionCLIP embeddings, segmentation, color analysis
- **llm/**: OpenAI GPT-4V for analysis and reasoning
- **storage/**: PostgreSQL with pgvector for similarity search
- **visualization/**: Gemini-based mannequin rendering

---

## 5. Frontend & Mobile Architecture

### iOS App Structure (Primary Interface)

```
ios/
├── App.tsx                    # Root component
├── src/
│   ├── screens/               # Main screens
│   │   ├── LiveScreen.tsx     # Voice assistant + camera (321 lines)
│   │   ├── ClosetScreen.tsx   # Digital wardrobe
│   │   ├── OutfitLabScreen.tsx # Outfit creation
│   │   ├── ProfileScreen.tsx   # Settings
│   │   └── OnboardingScreen.tsx
│   ├── components/            # Reusable UI components
│   │   ├── MiraOrb.tsx        # Animated AI orb (voice indicator)
│   │   ├── Sidebar.tsx        # Navigation drawer
│   │   └── ui/                # Base components (Button, Card, etc.)
│   ├── navigation/            # React Navigation setup
│   │   └── RootNavigator.tsx  # Tab + stack navigation
│   ├── services/              # Backend integration
│   │   ├── api/               # REST API client
│   │   │   ├── client.ts      # Axios instance
│   │   │   ├── auth.service.ts
│   │   │   ├── closet.service.ts
│   │   │   └── outfit.service.ts
│   │   └── livekit/           # LiveKit WebRTC
│   ├── contexts/              # Global state
│   │   ├── AuthContext.tsx    # Authentication
│   │   └── ThemeContext.tsx   # Dark/light theme
│   ├── hooks/                 # Custom hooks
│   │   ├── useLiveKit.ts      # LiveKit integration
│   │   └── useVoiceActivation.ts
│   ├── theme/                 # Design system
│   └── types/                 # TypeScript types
└── assets/                    # Images, fonts
```

### Design Pattern: Feature-Based Architecture with Context + Hooks

```
App
├── ThemeProvider
│   └── AuthProvider
│       └── NavigationContainer
│           └── RootNavigator
│               ├── TabNavigator (when authenticated)
│               │   ├── LiveScreen
│               │   ├── ClosetScreen
│               │   ├── OutfitLabScreen
│               │   └── ProfileScreen
│               └── OnboardingScreen (when not authenticated)
```

### Web Frontend (Admin/Testing)

The `frontend/` directory contains a Vite-based React web app that shares most components with the iOS app via `react-native-web`. Used primarily for development and testing.

---

## 6. Voice Agent (LiveKit)

### Architecture

The LiveKit voice agent (`livekit/agent.py`) enables real-time voice and video interaction with MIRA.

```
┌─────────────────────────────────────────────────────────────────┐
│                      LIVEKIT AGENT                              │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                    AUDIO PIPELINE                        │   │
│  │  ┌───────┐   ┌─────┐   ┌─────┐   ┌────────┐   ┌─────┐  │   │
│  │  │ Audio │──▶│ VAD │──▶│ STT │──▶│  Mira  │──▶│ TTS │  │   │
│  │  │ Track │   │Silero│   │Deep-│   │Controller│  │Open-│  │   │
│  │  │       │   │      │   │gram │   │        │   │ AI  │  │   │
│  │  └───────┘   └─────┘   └─────┘   └────────┘   └──┬──┘  │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                    VIDEO PIPELINE                        │   │
│  │  ┌───────┐   ┌──────────┐   ┌─────────────┐             │   │
│  │  │ Video │──▶│  Frame   │──▶│   latest    │             │   │
│  │  │ Track │   │ Capture  │   │   _frame    │             │   │
│  │  │       │   │ @1fps    │   │ (context)   │             │   │
│  │  └───────┘   └──────────┘   └─────────────┘             │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                    DATA CHANNEL                          │   │
│  │  Receive: camera_frame, add_to_closet, visualize_outfit │   │
│  │  Send: outfit_images, visualization_result               │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

### Key Components

| Component | Technology | Purpose |
|-----------|------------|---------|
| Voice Activity Detection | Silero VAD | Detect when user is speaking |
| Speech-to-Text | Deepgram | Transcribe user speech |
| Text-to-Speech | OpenAI TTS | Generate MIRA's voice |
| Request Processing | MiraController | Process transcribed requests |
| Video Capture | LiveKit | Capture camera frames for visual context |

### State Management

- `latest_frame`: Latest camera frame (bytes, ~1/sec)
- `is_speaking`: TTS output in progress (prevents echo)
- `last_speech_end_time`: Cooldown timer after TTS
- `is_processing`: Request processing lock (prevents duplicates)

---

## 7. AI/ML Pipeline

### Image Processing Pipeline

```
Raw Image (camera/upload)
        ↓
┌───────────────────────────────────────┐
│  1. PREPROCESSING                      │
│  - Resize to max 2000px               │
│  - JPEG compression (95-99% quality)  │
│  - Orientation correction             │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  2. SEGMENTATION (SegFormer B2)       │
│  - 18 clothing classes                │
│  - Background removal                 │
│  - Mask generation                    │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  3. EMBEDDING (FashionCLIP)           │
│  - 512-dimensional vector             │
│  - Stored in pgvector                 │
│  - Enables similarity search          │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  4. SEMANTIC ANALYSIS (GPT-4V)        │
│  - 13 semantic descriptors            │
│  - Category, color, style             │
│  - Formality, vibes, occasions        │
└───────────────────────────────────────┘
```

### Semantic Descriptors (13 Fields)

```json
{
  "category": "upper_clothes | pants | shoes | ...",
  "color": "primary color name",
  "secondary_color": "if applicable",
  "style": "casual | formal | sporty | ...",
  "formality": 1-10,
  "season": "spring | summer | fall | winter | all",
  "material": "cotton | denim | silk | ...",
  "pattern": "solid | striped | plaid | ...",
  "fit": "slim | regular | oversized | ...",
  "brand": "if visible",
  "vibes": ["list", "of", "aesthetic", "vibes"],
  "occasions": ["work", "casual", "party", ...],
  "description": "natural language description"
}
```

### Outfit Generation Algorithm

```
User Request ("casual outfit for brunch")
        ↓
┌───────────────────────────────────────┐
│  1. TARGET INFERENCE                   │
│  - Parse occasion, formality, tone    │
│  - Extract constraints from request   │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  2. CANDIDATE RETRIEVAL               │
│  - Vector similarity search           │
│  - Filter by category, formality      │
│  - Get tops, bottoms, shoes           │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  3. COMBINATION SCORING               │
│  - Structural rules (30%)             │
│    • Color compatibility              │
│    • Formality matching               │
│    • Category balance                 │
│  - GPT-4V judgment (70%)              │
│    • Style coherence                  │
│    • Occasion appropriateness         │
└───────────────┬───────────────────────┘
                ↓
┌───────────────────────────────────────┐
│  4. RANKING & SELECTION               │
│  - Return top N outfits               │
│  - Include reasoning                  │
│  - Generate preview images            │
└───────────────────────────────────────┘
```

### Outfit Scoring (Hybrid System)

- **30% Structural Rules**: Color theory, formality matching, category balance
- **70% GPT-4V Judgment**: Style coherence, occasion appropriateness, aesthetic appeal

---

## 8. Database Design

### Schema Overview

```
┌──────────────────────────────────┐
│           USERS                  │
│──────────────────────────────────│
│ PK  user_id (UUID)              │
│     name (VARCHAR)               │
│     style_preferences (JSONB)    │
│     color_preferences (JSONB)    │
│     created_at (TIMESTAMP)       │
└──────────────────────────────────┘
         │ 1:N
         ▼
┌──────────────────────────────────┐
│       CLOSET_ITEMS               │
│──────────────────────────────────│
│ PK  item_id (UUID)              │
│ FK  user_id (UUID)              │
│     category (VARCHAR)           │
│     color (VARCHAR)              │
│     style (VARCHAR)              │
│     image_data (BYTEA)           │
│     image_embedding (vector(512))│  ← FashionCLIP
│     text_embedding (vector(512)) │  ← Text search
│     semantic_data (JSONB)        │  ← 13 descriptors
│     lifecycle_state (VARCHAR)    │  ← ACTIVE/ARCHIVED/...
└──────────────────────────────────┘
         │ N:M
         ▼
┌──────────────────────────────────┐
│       OUTFIT_ITEMS (Junction)    │
│──────────────────────────────────│
│ FK  outfit_id (UUID)            │
│ FK  item_id (UUID)              │
│     position (INTEGER)           │
└──────────────────────────────────┘
         │
         ▼
┌──────────────────────────────────┐
│          OUTFITS                 │
│──────────────────────────────────│
│ PK  outfit_id (UUID)            │
│ FK  user_id (UUID)              │
│     score (DECIMAL)              │
│     event (VARCHAR)              │
│     reasoning (TEXT)             │
│     context (JSONB)              │
│     preview_image (BYTEA)        │
└──────────────────────────────────┘
```

### Vector Search (pgvector)

```sql
-- Similarity search example
SELECT item_id, category, color,
       1 - (image_embedding <=> query_embedding) AS similarity
FROM closet_items
WHERE user_id = $1
  AND lifecycle_state = 'ACTIVE'
ORDER BY image_embedding <=> query_embedding
LIMIT 10;
```

### Key Indexes

- `idx_closet_user_id`: Fast lookups of user's items
- `idx_closet_category`: Filter by clothing category
- `idx_outfit_user_id`: Fast outfit history queries
- `idx_outfit_score`: Find highest-rated outfits

---

## 9. Key User Flows

### 1. Add Item to Closet

**Duration**: 30-40 seconds

```
User takes photo → API receives image (base64)
    → SegFormer B2 segments clothing
    → FashionCLIP generates 512-dim embedding
    → GPT-4V extracts 13 semantic attributes
    → PostgreSQL stores item + embedding
    → Response: "Added blue sweater to closet!"
```

### 2. Generate Outfit Recommendation

**Duration**: 10-15 seconds

```
User: "casual outfit for brunch"
    → Intent classification
    → Target inference (occasion, formality)
    → Vector similarity search (find matching items)
    → Candidate combination generation
    → Hybrid scoring (rules + GPT-4V)
    → Return top outfits with reasoning
```

### 3. Voice Conversation (LiveKit)

```
User speaks → Silero VAD detects speech
    → Deepgram STT transcribes
    → MiraController processes request
    → Methods execute (generation/rating/retrieval)
    → Response formatted
    → OpenAI TTS synthesizes voice
    → Audio streams back to user
```

### 4. Rate Outfit

```
User: "rate this outfit"
    → Capture current camera frame
    → GPT-4V analyzes outfit composition
    → Hybrid scoring (structural + AI)
    → Return score (1-10) with improvement suggestions
```

---

## 10. Current Capabilities (V1)

### ✅ What V1 Has

- Camera-based item addition with AI analysis
- AI outfit generation based on occasion/weather/style
- Outfit rating with detailed feedback
- Voice interaction via LiveKit agent
- JWT authentication with secure sessions
- PostgreSQL + pgvector for semantic search
- Dark/light theme support
- 4 main screens: Live, Closet, Outfit Lab, Profile

### ❌ What V1 Does NOT Have

- Pinterest integration (exists but not fully tested)
- Outfit calendar/scheduling (endpoints exist, frontend incomplete)
- Outfit visualization on mannequin (preview only)
- Advanced filters (brand, material search)
- Social features (sharing, following)
- Weather-based recommendations (API exists, not integrated)
- Multi-garment background removal (single items only)
- Android support (iOS only)
- Offline mode

---

## 11. V1.5 Roadmap

**Timeline**: January 7, 2026 - March 31, 2026 (12 weeks)

### High Priority Features

| Feature | Description | Status |
|---------|-------------|--------|
| Fashion Analysis Anchor Points | Improve outfit quality/fit accuracy with body proportions | Planned |
| Improved Ingestion with Photo Feedback | Better onboarding with real-time photo quality feedback | Planned |
| Shopping Gap Analysis | Identify missing wardrobe pieces | Planned |
| Manual Search Marketplace | Shop with closet-aware recommendations | Planned |
| Weather Integration | Context-aware outfit suggestions | Planned |
| Store Skin Tone Data | Personalized color analysis | Planned |

### Color Palette Analysis (In Development)

```
Selfie → Face Detection → Region Segmentation → LAB/HSV
    → Extract: Skin, Hair, Eye colors
    → Palette Classifier (Soft Autumn, Cool Winter, etc.)
    → Store in user_color_profiles table
```

### Closet Gap Analysis

Multi-dimensional wardrobe analysis across 6 dimensions:
1. Category Coverage (missing essential types)
2. Color Diversity (underrepresented colors)
3. Occasion Readiness (formality gaps)
4. Versatility (low outfit combination items)
5. Usage Patterns (high-wear items needing backup)
6. Seasonal Coverage (weather/season gaps)

---

## 12. Critical Files Reference

### Backend - Must Understand

| File | Lines | Purpose | Risk Level |
|------|-------|---------|------------|
| `controller/mira_controller.py` | ~3384 | Main orchestration, all requests flow through | 🔴 CRITICAL |
| `controller/intent_classifier.py` | ~400 | Intent understanding | 🔴 CRITICAL |
| `methods/generation.py` | ~4234 | Outfit creation algorithm | 🔴 CRITICAL |
| `methods/rating.py` | ~835 | Hybrid scoring system | 🟠 HIGH |
| `methods/retrieval.py` | ~462 | Vector search + filtering | 🟠 HIGH |
| `services/llm/openai_client.py` | ~488 | GPT-4V integration | 🔴 CRITICAL |
| `services/storage/closet_db.py` | ~659 | All database operations | 🔴 CRITICAL |
| `services/computer_vision/fashion_clip.py` | ~379 | Embedding generation | 🔴 CRITICAL |
| `api/routes/closet.py` | ~1165 | Wardrobe CRUD | 🟠 HIGH |
| `api/routes/outfits.py` | ~1139 | Outfit operations | 🟠 HIGH |

### Frontend/iOS - Must Understand

| File | Purpose |
|------|---------|
| `ios/App.tsx` | Root component, providers |
| `ios/src/screens/LiveScreen.tsx` | Voice assistant UI |
| `ios/src/screens/ClosetScreen.tsx` | Digital wardrobe |
| `ios/src/screens/OutfitLabScreen.tsx` | Outfit creation |
| `ios/src/services/api/client.ts` | API communication |
| `ios/src/contexts/AuthContext.tsx` | Authentication state |

### LiveKit Agent

| File | Purpose |
|------|---------|
| `livekit/agent.py` | Main voice agent (~932 lines) |
| `livekit/token_server.py` | Token generation |

---

## 13. Design Patterns & Conventions

### Backend Patterns

1. **Orchestrator Pattern** (Controller): MiraController coordinates all requests
2. **Strategy Pattern** (Intent Handlers): Different handlers for different intents
3. **Service Layer Pattern** (Services): Clean interfaces to external APIs
4. **Data Access Object Pattern** (Storage): ClosetDatabase wraps all DB operations
5. **Facade Pattern** (Computer Vision): Clean API hiding model complexity

### Code Conventions

- **Python**: 
  - Type hints everywhere
  - Async/await for I/O operations
  - Lazy-loaded singletons for expensive resources
  - Context managers for database transactions

- **TypeScript**:
  - Strict mode enabled
  - Interface-first design
  - Custom hooks for reusable logic
  - Context + hooks for state management

### API Response Format

```json
{
  "status": "success" | "error",
  "data": { ... },
  "message": "Human-readable message",
  "error": "Error details if status is error"
}
```

---

## 14. Integration Points

### External APIs

| Service | Purpose | Auth |
|---------|---------|------|
| OpenAI GPT-4V | Visual analysis, scoring | API Key |
| OpenAI TTS | Voice synthesis | API Key |
| Deepgram | Speech-to-text | API Key |
| LiveKit Cloud | Real-time voice/video | API Key + Secret |
| Pinterest (planned) | Board sync, style DNA | OAuth 2.0 |
| Weather API (planned) | Context-aware suggestions | API Key |

### Environment Variables

```bash
# Required
OPENAI_API_KEY=sk-...
DATABASE_URL=postgresql://...
JWT_SECRET_KEY=...

# LiveKit
LIVEKIT_URL=wss://...
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...

# Voice
DEEPGRAM_API_KEY=...

# Optional
GOOGLE_API_KEY=...      # For Gemini visualization
PINTEREST_CLIENT_ID=... # For Pinterest integration
```

---

## 15. Known Limitations

### Technical Limitations

1. **Single Item Processing**: Background removal works for single items only
2. **iOS Only**: No Android support yet
3. **No Offline Mode**: Requires backend connection
4. **Session-Based Voice**: No persistent voice conversation history
5. **Image Quality Sensitivity**: CV models sensitive to lighting/angle

### Performance Characteristics

| Operation | Typical Duration |
|-----------|------------------|
| Add item to closet | 30-40 seconds |
| Generate outfit | 10-15 seconds |
| Rate outfit | 5-10 seconds |
| Voice response | 2-5 seconds |

### Scalability Considerations

- Database connection pooling now implemented via `psycopg2.pool.ThreadedConnectionPool`
- No request queuing for AI operations
- Single LiveKit agent instance per user
- Embeddings computed synchronously

---

## Appendix: Quick Reference Commands

### Local Development

```bash
# Start PostgreSQL
docker start mira-postgres

# Start Backend
cd backend && source .venv/bin/activate
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload

# Start Frontend (iOS)
cd ios && npm start

# Start LiveKit Agent
cd livekit && python agent.py dev
```

### Database Operations

```bash
# Connect to database
psql $DATABASE_URL

# Apply schema
psql $DATABASE_URL < backend/services/storage/schema.sql

# Admin utilities
python backend/services/storage/admin.py stats
python backend/services/storage/admin.py dump
```

### Testing Endpoints

```bash
# Health check
curl http://localhost:8000/health

# Register user
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"test@example.com","password":"password123","name":"Test"}'

# Authenticated request
curl http://localhost:8000/user/profile \
  -H "Authorization: Bearer $TOKEN"
```

---

*This document provides the complete technical context for the Mira AI Fashion Assistant platform. For implementation details, refer to the individual `agent.md` files in each module directory.*
