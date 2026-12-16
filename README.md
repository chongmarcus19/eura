# Eura

**A voice-first AI style coach for iOS.** You tap a button and talk to Eura about what to wear. When you ask her to ("Eura, look at this"), she looks through the camera and gives a stylist's read of the outfit. She learns your taste from conversation, not from a closet you have to catalogue.

Built by **Marcus Chong** and **Wahab Akanbi**, September 2025 – December 2026. Eura ran as an external TestFlight beta and is now shut down. This repository is the full codebase, kept as a record of the work. It no longer runs against live services: the API keys are revoked and the backend is offline.

<p align="center">
  <img src="docs/media/eura-voice.gif" width="240" alt="Voice coaching: tap the orb and talk to Eura">
  &nbsp;
  <img src="docs/media/eura-chat.jpg" width="240" alt="A text conversation with Eura, with product suggestions inline">
  &nbsp;
  <img src="docs/media/eura-mart.gif" width="240" alt="The Mart feed: products ranked to the user's taste, with like and dislike">
</p>
<p align="center"><sub>Voice coaching · a text conversation · the Mart feed (screen recordings of the iOS app)</sub></p>

## What it does

- **Voice coaching.** A spoken conversation about outfits, occasions and taste, with Hume EVI handling speech and our backend generating every reply.
- **Camera only when invited.** The camera opens for a few seconds when the user asks, then closes. Nothing is captured passively.
- **Stylist-level judgement.** A curated fashion knowledge layer (333 hand-reviewed rules on proportion, colour, occasion, layering and brand positioning) feeds a staged reasoning pipeline, so advice is specific rather than generic.
- **A silent wardrobe model.** Garments seen on camera are segmented and embedded; garments mentioned in conversation are recorded as text. Eura uses both without the user ever managing an inventory.
- **Mart.** A daily shopping feed of real products, ranked against the user's taste profile and what they already own.

## Architecture

The phone talks to Hume for audio, Hume calls our backend for words, and a second socket carries photos and cards.

```mermaid
flowchart TD
  subgraph PHONE["iPhone app"]
    APP["Live screen, Mart tab, onboarding"]
  end
  subgraph HUME["Hume EVI (external)"]
    EVI["Speech to text, turn detection, text to speech"]
  end
  subgraph BACKEND["FastAPI backend"]
    CLM["Voice door: api/routes/hume.py"]
    CTRL["Controller: intent, prompt, model call, rewriter"]
    KNOW["Knowledge layer: 333 rules, 156-brand graph, web search"]
    REAS["Photo reasoner and closet ingest"]
    MART["Shopping engine"]
    MEM["Memory: load at session start, distill at end"]
  end
  subgraph EXT["Outside services"]
    LLM["OpenAI models"]
    SRCH["Shopify Catalog, SerpAPI, Tavily"]
  end
  DB[("PostgreSQL + pgvector")]
  APP -- "audio socket" --> EVI
  EVI -- "POST /chat/completions" --> CLM
  APP -- "sidecar socket: photos, cards" --> CLM
  CLM -- "awaits, 30 s cap" --> CTRL
  CTRL --> KNOW
  CTRL --> MEM
  CTRL -. "background" .-> REAS
  CTRL -. "background" .-> MART
  CTRL --> LLM
  REAS --> LLM
  KNOW --> SRCH
  MART --> SRCH
  MEM --> DB
  REAS --> DB
  MART --> DB
```

Solid arrows: the spoken turn waits for them. Dotted arrows: started in the background; the result arrives later, on the sidecar or on the next turn.

**Three connections make a conversation:**

1. **Phone ↔ Hume (audio).** The app opens a WebSocket straight to Hume with a short-lived token our backend mints. Hume handles speech recognition, detects when you stop talking, and speaks the reply. Our code never touches audio.
2. **Hume → backend (words).** Hume treats our backend as its "custom language model" and POSTs an OpenAI-style chat request to `/chat/completions`. Every word Eura says comes from our controller.
3. **Phone ↔ backend (sidecar).** A second WebSocket carries everything that isn't speech: photos going up, product cards and "open the camera" commands coming down.

**Models by job:**

| Job | Model |
|---|---|
| Coaching reply (what she says) | OpenAI GPT-5.6 Terra, with Claude Sonnet 4.6 as the rollback |
| Intent classification | Regex rules first, then GPT-4o-mini |
| Photo reasoning (observation, the read, the room, the call) | GPT-4o, with structured outputs checked against the knowledge layer |
| Photo reasoning: taste fit | GPT-5.6 Terra |
| Memory extraction, session summaries, shopping query planning | GPT-4o-mini |
| Garment segmentation and embeddings | SegFormer and FashionCLIP, run locally on the server |
| Simulated users in the test harness | Qwen3-VL 8B on vLLM, on a GPU instance |

The coaching model went from Gemini 2.5 Flash to Claude Haiku 4.5, Claude Sonnet 4.6 and then GPT-5.6 Terra. Each switch followed a blind comparison on paired transcripts and a camera test wave.

**Testing at scale:** eight MCP servers drive the real controller with seeded personas over multi-day arcs. Because a local model plays the user, a multi-turn coaching wave costs only Eura's own model spend.

## By the numbers

| | |
|---|---|
| Commits on `main` | 2,700 over 15 months, 720+ pull requests |
| Backend | about 197,000 lines of Python across 28 service packages |
| iOS app | about 21,000 lines of TypeScript |
| Tests | about 14,000 backend test cases in 551 files, plus 2,300 harness tests and 21 frontend suites |
| Database | 80 migrations, PostgreSQL with pgvector |

## Tech stack

- **App:** Expo, React Native, TypeScript, NativeWind, a custom native audio module
- **Backend:** Python 3.11, FastAPI, PostgreSQL, pgvector, psycopg2
- **AI:** OpenAI (GPT-5.6 Terra, GPT-4o, GPT-4o-mini), Anthropic Claude, Google Gemini, Hume EVI, FashionCLIP, SegFormer
- **Retrieval:** Shopify Catalog, SerpAPI, Tavily
- **Infrastructure (while live):** Railway, AWS (EC2, S3, SES), Sentry, GitHub Actions

## Repository layout

| Path | What's there |
|---|---|
| `backend/` | FastAPI app: `api/` routes, `controller/`, `services/` (reasoner, fashion knowledge, closet, Mart, voice, onboarding), `migrations/`, `tests/` |
| `frontend/` | Expo iOS app |
| `harness/` | Multi-turn test harness, simulated personas and scorecards |
| `backend/*_mcp/` | MCP servers used to drive and inspect the real backend |
| `docs/` | Design log, design specs, fashion-knowledge notes and three security audits ([`docs/security/`](docs/security/)) |
| `knowledge-mining/`, `pinterest_mining/` | Pipelines used to research and draft the fashion knowledge layer |

## Running it locally

The code runs, but every external service needs your own keys (Anthropic, OpenAI, Hume, a PostgreSQL database with pgvector). Start with the `.env.example` files in `backend/` and `frontend/`; [`CLAUDE.md`](CLAUDE.md) covers conventions and commands.

```bash
# Backend
cd backend && uvicorn api.main:app --reload --port 8000

# iOS app (simulator)
cd frontend && npx expo run:ios

# Tests
make gates
```

## What we'd do differently

- **Split the controller earlier.** `eura_controller.py`, `response_rewriter.py` and the chat handler each grew past 4,500 lines. Behaviour was added where the turn already was, and the files became the place everything met.
- **Fix the model, not the output.** `response_rewriter.py` and `coaching_keywords.py` post-process every reply with thousands of lines of rules. Each rule answered a real failure, but none had an exit condition. We would tie each rule to a measured failure rate and delete it once the prompt or model fixed the failure at the source.
- **Narrower error handling.** Background work on the voice path catches broad exceptions on purpose, so a failed card never costs a spoken turn. The same pattern spread to code where a crash would have been the more useful signal.
- **Keep planning references out of code.** Many comments still cite a private planning board ("board #163") or an internal test round. They made sense to the two of us and mean nothing to anyone else.

## Credits

Third-party data and media are listed in [`CREDITS.md`](CREDITS.md). See [`LICENSE`](LICENSE) for terms.

Some evaluation runs used outfit photos from public Reddit posts. Those photos were only used for internal testing and are not stored in this repository; filenames in eval fixtures refer to them.
