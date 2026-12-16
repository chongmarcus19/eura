# Eura

**Eura is an AI personal stylist for iPhone that helps you decide what to wear and how to make an outfit work.** Talk to Eura about where you’re going, or ask it to look at what you’re wearing through your camera. It tells you what works and what it would change, and remembers your preferences across conversations.

Built by **Marcus Chong** and **Wahab Akanbi** from September 2025 to December 2026. Released through TestFlight. The hosted app shut down in December 2026.

<p align="center">
  <img src="docs/media/eura-voice.gif" width="240" alt="Voice conversation with Eura">
  &nbsp;
  <img src="docs/media/eura-chat.jpg" width="240" alt="Text conversation with Eura showing product suggestions">
  &nbsp;
  <img src="docs/media/eura-mart.gif" width="240" alt="Personalized shopping feed with like and dislike controls">
</p>
<p align="center"><sub>Voice conversation · Text chat · Personalized shopping feed</sub></p>

## What you could do

- **Talk through what to wear.** Describe the occasion, ask how to style a piece, or talk through an outfit by voice or text.
- **Show Eura your outfit.** The camera opened briefly when asked. Eura used a curated set of 333 hand-reviewed fashion rules covering proportion, color, layering, occasion, and brand positioning to give specific feedback.
- **Pick up where you left off.** Eura remembered your preferences and the clothes you’d shown or mentioned, so it could suggest combinations using pieces you already owned.
- **Browse a personalized shopping feed.** The in-app feed, called Mart, refreshed daily with products ranked by your taste and the clothes you already owned. You could like or dislike items to shape future recommendations.

## Architecture

The iPhone app streamed audio directly to Hume EVI. Hume handled speech recognition, turn detection, and speech synthesis, while the FastAPI backend generated the replies. A separate WebSocket between the app and the backend carried photos, product cards, and camera controls.

```mermaid
flowchart TD
  APP["iPhone app"]
  EVI["Hume EVI"]
  API["FastAPI voice routes"]
  CTRL["Conversation controller"]
  KNOW["Fashion knowledge and web search"]
  REAS["Photo reasoning and garment extraction"]
  MART["Shopping engine"]
  MEM["Session memory"]
  LLM["Language models"]
  SRCH["Shopify Catalog, SerpAPI, Tavily"]
  DB[("PostgreSQL + pgvector")]

  APP -- "Audio WebSocket" --> EVI
  EVI -- "POST /chat/completions" --> API
  APP <-->|"Photos, cards, camera controls"| API
  API --> CTRL
  CTRL --> KNOW
  CTRL --> MEM
  CTRL --> LLM
  CTRL -. "Background" .-> REAS
  CTRL -. "Background" .-> MART
  REAS --> LLM
  KNOW --> SRCH
  MART --> SRCH
  MEM --> DB
  REAS --> DB
  MART --> DB
```

The app connected to Hume using a short-lived token issued by the backend. Hume sent OpenAI-compatible chat requests to `/chat/completions`, where the controller classified intent, retrieved relevant knowledge and memory, and generated a reply. Photo analysis and shopping retrieval could run in the background, with results sent over the app’s WebSocket or used in a later turn.

The backend stored preferences and session summaries in PostgreSQL. It used SegFormer and FashionCLIP to extract and represent garments seen on camera, and stored clothes mentioned in conversation as text.

### Model routing

| Task | Model |
|---|---|
| Styling replies | OpenAI GPT-5.6 Terra, with Claude Sonnet 4.6 available for rollback |
| Intent classification | Regex rules, followed by GPT-4o-mini when needed |
| Outfit analysis | GPT-4o with structured outputs checked against the fashion knowledge layer |
| Assessing how an outfit fit the user’s taste | GPT-5.6 Terra |
| Memory extraction, session summaries, and shopping query planning | GPT-4o-mini |
| Garment segmentation and embeddings | SegFormer and FashionCLIP, run on the backend server |

## Evaluation

The [evaluation harness](harness/) ran scripted scenarios against the Eura backend. A self-hosted Qwen3-VL 8B model played users with defined personas, sent messages through a Model Context Protocol (MCP) server, and recorded full conversations and structured diagnostics. Scenarios could span multiple sessions to test whether Eura carried a user’s preferences forward.

We used blind comparisons of paired transcripts and separate camera tests to choose coaching models. The coaching model moved from Gemini 2.5 Flash to Claude Haiku 4.5, Claude Sonnet 4.6, and GPT-5.6 Terra.

The repository also includes MCP servers for driving the coaching and shopping flows and inspecting backend state during tests.

## Tech stack

| Layer | Technologies |
|---|---|
| iOS app | Expo, React Native, TypeScript, NativeWind, custom native audio module |
| Backend | Python 3.11, FastAPI, PostgreSQL, pgvector, psycopg2 |
| Voice and model serving | Hume EVI, OpenAI, Anthropic, Google Gemini, vLLM |
| Product and web retrieval | Shopify Catalog, SerpAPI, Tavily |
| Infrastructure | Railway, AWS EC2, S3, SES, Sentry, GitHub Actions |

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI routes, conversation controller, feature services, migrations, and tests |
| `frontend/` | Expo iOS app |
| `harness/` | Multi-turn evaluation harness, simulated personas, scenarios, and scorecards |
| `backend/*_mcp/` | MCP servers for testing and inspecting the backend |
| `docs/` | Design log, specs, fashion knowledge notes, and [security audits](docs/security/) |
| `knowledge-mining/`, `pinterest_mining/` | Research pipelines used to build the fashion knowledge layer |

## Running it locally

You’ll need Python 3.11, Node.js, Xcode for the iOS simulator, and a PostgreSQL database with pgvector. Use the `.env.example` files in `backend/` and `frontend/` to configure the app, database, and credentials for the services you plan to use. See [`CLAUDE.md`](CLAUDE.md) for project conventions and database migrations.

From the repository root, create the Python environment expected by `make gates` and install the backend dependencies into it.

```bash
python3.11 -m venv backend/.venv311
source backend/.venv311/bin/activate
```

Once you’ve installed the backend dependencies and applied the database migrations, start the API.

```bash
cd backend
uvicorn api.main:app --reload --port 8000
```

In a separate terminal, start the iOS app from the repository root.

```bash
cd frontend
npm install
npx expo run:ios
```

Run the backend and harness test suites from the repository root.

```bash
make gates
```

## Credits

Third-party data and media are listed in [`CREDITS.md`](CREDITS.md). See [`LICENSE`](LICENSE) for terms.

Some internal evaluations used outfit photos from public Reddit posts. The repository contains fixture filenames referencing those photos. The photos themselves were kept outside the repository.
