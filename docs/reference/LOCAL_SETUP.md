# Mira Local Development Setup Guide

Complete guide for setting up Mira on macOS for local development.

> **EC2 Instance Note**: This EC2 hosts two parallel Mira instances:
> - `/home/ubuntu/<founder>/Mira` (Marcus's instance)
> - `/home/ubuntu/<founder>/Mira` (Eura's instance)
>
> This setup guide refers to the marcuschong instance. Both share the same PostgreSQL database and system dependencies.

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Database Setup](#step-1-database-setup-postgresql--pgvector)
3. [Backend Setup](#step-2-backend-setup)
4. [Frontend Setup](#step-3-frontend-setup)
5. [LiveKit Voice Agent Setup](#step-4-livekit-voice-agent-setup)
6. [Running All Services](#running-all-services)
7. [Physical iOS Device Setup](#physical-ios-device-setup)
8. [Quick Start Commands](#quick-start-commands)
9. [Creating a Test User](#creating-a-test-user)
10. [Troubleshooting](#troubleshooting)
11. [API Endpoints Reference](#api-endpoints-reference)
12. [Architecture Overview](#architecture-overview)

---

## Prerequisites

- **macOS** (Apple Silicon or Intel)
- **Python 3.11 or 3.12** (not 3.14 - ML packages don't support it yet)
- **Node.js 18+**
- **Docker** (for PostgreSQL)
- **Xcode** (for iOS development)
- **EAS CLI** (for physical device builds)

### Check/Install Prerequisites

```bash
# Check Python version (need 3.11 or 3.12)
python3 --version

# If you have Python 3.14, install 3.12:
brew install python@3.12

# Check Node.js
node --version

# Check Docker
docker --version

# Check Xcode
xcodebuild -version

# Install EAS CLI globally
npm install -g eas-cli

# Login to Expo account
eas login
```

---

## Step 1: Database Setup (PostgreSQL + pgvector)

Using Docker (recommended):

```bash
# Start PostgreSQL with pgvector
docker run -d \
  --name mira-postgres \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=mira_db_2025 \
  -e POSTGRES_DB=mira_db \
  -p 5432:5432 \
  pgvector/pgvector:pg15

# Wait for it to start
sleep 5

# Enable pgvector extension
docker exec mira-postgres psql -U postgres -d mira_db -c "CREATE EXTENSION IF NOT EXISTS vector;"

# Apply the schema
docker exec -i mira-postgres psql -U postgres -d mira_db < backend/services/storage/schema.sql

# Create the user_style_dna table (required for auth)
docker exec mira-postgres psql -U postgres -d mira_db -c "CREATE TABLE IF NOT EXISTS user_style_dna (user_id UUID PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE, style_preferences JSONB DEFAULT '{}', color_preferences JSONB DEFAULT '{}', embedding vector(512), source VARCHAR(50) DEFAULT 'manual', item_count INTEGER DEFAULT 0, cluster_count INTEGER DEFAULT 0, confidence FLOAT DEFAULT 0.0, last_synced_at TIMESTAMP WITH TIME ZONE, created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP);"
```

**Useful Docker commands:**
```bash
docker stop mira-postgres   # Stop database
docker start mira-postgres  # Start database
docker logs mira-postgres   # View logs
docker ps                   # Check running containers
```

---

## Step 2: Backend Setup

```bash
cd backend

# Create virtual environment with Python 3.12
/opt/homebrew/bin/python3.12 -m venv .venv
# Or if python3.12 is in your PATH:
# python3.12 -m venv .venv

# Activate virtual environment
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# If you get bcrypt errors, downgrade bcrypt:
pip install bcrypt==4.0.1
```

### Configure Environment

The `backend/.env` file should already be configured. Verify these settings:

```bash
# Database (matches Docker setup)
DB_HOST=localhost
DB_PORT=5432
DB_NAME=mira_db
DB_USER=postgres
DB_PASSWORD=mira_db_2025

# API Configuration
API_HOST=0.0.0.0
API_PORT=8000

# API Keys (get your own or use existing)
OPENAI_API_KEY=sk-...

# JWT Configuration
JWT_SECRET_KEY=test-jwt-secret-placeholder
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=30
```

### Run the Backend

```bash
cd backend
source .venv/bin/activate
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

**Verify it's running:**
```bash
curl http://localhost:8000/health
# Should return: {"status":"healthy","version":"1.0.0","service":"mira-backend"}
```

---

## Step 3: Frontend Setup

```bash
cd frontend

# Install dependencies (must reinstall - EC2 node_modules won't work on macOS)
rm -rf node_modules
npm install

# Fix permissions if needed
chmod +x node_modules/.bin/*
```

### Configure Environment

The `frontend/.env` configuration depends on how you're running the app:

**For iOS Simulator (localhost works):**
```
EXPO_PUBLIC_API_URL=http://localhost:8000
EXPO_PUBLIC_LIVEKIT_URL=wss://mira-rvhbkbvn.livekit.cloud
```

**For Physical iOS Device (use your computer's IP):**
```bash
# Find your local IP address
ipconfig getifaddr en0
# Example output: 192.168.0.51
```

Then set in `frontend/.env`:
```
EXPO_PUBLIC_API_URL=http://192.168.0.51:8000
EXPO_PUBLIC_LIVEKIT_URL=wss://mira-rvhbkbvn.livekit.cloud
```

### Run the Frontend (Simulator)

```bash
npx expo start --ios
```

> **Note:** The iOS Simulator cannot access the camera or microphone. For full functionality testing, use a physical iOS device (see [Physical iOS Device Setup](#physical-ios-device-setup)).

---

## Step 4: LiveKit Voice Agent Setup

The LiveKit agent handles voice interactions with the AI fashion assistant. It connects to LiveKit Cloud for WebRTC infrastructure.

```bash
cd livekit

# Uses the same virtual environment as backend
source ../backend/.venv/bin/activate

# Run the agent
python agent.py dev
```

### LiveKit Configuration

The `livekit/.env` should contain:
```
LIVEKIT_URL=wss://mira-rvhbkbvn.livekit.cloud
LIVEKIT_API_KEY=LIVEKIT_KEY_PLACEHOLDER
LIVEKIT_API_SECRET=LIVEKIT_SECRET_PLACEHOLDER
OPENAI_API_KEY=sk-...
DEEPGRAM_API_KEY=84ed93de...
```

When the agent starts successfully, you'll see:
```
======================================================================
🎙️ STARTING MIRA VOICE AGENT
LiveKit URL: wss://mira-rvhbkbvn.livekit.cloud
======================================================================
```

---

## Running All Services

You need **4 terminal windows**:

### Terminal 1: Database
```bash
docker start mira-postgres
```

### Terminal 2: Backend API
```bash
cd backend
source .venv/bin/activate
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

### Terminal 3: LiveKit Agent
```bash
cd livekit
source ../backend/.venv/bin/activate
python agent.py dev
```

### Terminal 4: Frontend
```bash
cd frontend
npx expo start --ios
# Or for development client:
npx expo start --dev-client
```

---

## Physical iOS Device Setup

The iOS Simulator cannot access the camera or microphone. To test full functionality (taking photos, voice interaction), you need to run on a physical iOS device.

### Option 1: EAS Development Build (Recommended)

This creates an installable development build that connects to your local Metro bundler.

#### Step 1: Configure for Local Network

Get your computer's local IP address:
```bash
ipconfig getifaddr en0
# Example: 192.168.0.51
```

Update `frontend/.env`:
```
EXPO_PUBLIC_API_URL=http://192.168.0.51:8000
EXPO_PUBLIC_LIVEKIT_URL=wss://mira-rvhbkbvn.livekit.cloud
```

#### Step 2: Build the Development Client

```bash
cd frontend

# Login to Expo (if not already)
eas login

# Build for physical iOS device
eas build --profile development --platform ios
```

This will:
- Build a development client with expo-dev-client
- Use internal distribution (installable via QR code)
- Take 10-15 minutes on EAS servers

#### Step 3: Install on Device

1. When the build completes, you'll get a QR code or download link
2. Scan the QR code with your iPhone camera
3. Follow prompts to install the app
4. Trust the developer certificate in **Settings > General > VPN & Device Management**

#### Step 4: Connect to Metro

1. Start all backend services (database, API, LiveKit agent)
2. Start Metro bundler:
   ```bash
   cd frontend
   npx expo start --dev-client
   ```
3. Open the Mira app on your iPhone
4. The app will show a screen to enter the dev server URL
5. Enter your computer's IP: `192.168.0.51:8081`
   - Or scan the QR code shown in the Metro terminal

#### Step 5: Verify Connection

The app should connect and show logs like:
```
[API] Using configured API URL: http://192.168.0.51:8000
Connection state changed: connected
Connected to LiveKit room
```

### Option 2: Direct Device Build

If you have Xcode configured with your Apple Developer account:

```bash
cd frontend

# Connect iPhone via USB
# Run directly on device
npx expo run:ios --device
```

### Network Requirements

- Your iPhone and computer must be on the **same WiFi network**
- The computer's firewall must allow connections on ports **8000** (API) and **8081** (Metro)
- If using a VPN, you may need to disconnect or configure split tunneling

---

## Quick Start Commands

If everything is already set up, use these commands to start development:

```bash
# Terminal 1: Start database
docker start mira-postgres

# Terminal 2: Start backend
cd backend && source .venv/bin/activate && uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload

# Terminal 3: Start LiveKit agent
cd livekit && source ../backend/.venv/bin/activate && python agent.py dev

# Terminal 4: Start frontend
cd frontend && npx expo start --dev-client
```

### One-liner to check all services:
```bash
# Check database
docker ps | grep mira-postgres

# Check backend
curl -s http://localhost:8000/health | jq

# Check if ports are in use
lsof -i :5432 -i :8000 -i :8081
```

---

## Creating a Test User

The app will auto-register users, but you can create one manually:

```bash
# Via API
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"name": "Test User", "email": "test@example.com", "password": "password123"}'

# Or directly in database
docker exec mira-postgres psql -U postgres -d mira_db -c \
  "INSERT INTO users (user_id, name, email, password_hash, preferences) VALUES ('11111111-1111-1111-1111-111111111111', 'Test User', 'test@example.com', '\$2b\$12\$LQv3c1yqBWVHxkd0LHAkCOYz6TtxMQJqhN8/X4.q1lC3kN3qJ6GdS', '{}');"
# Password is: password123
```

---

## Troubleshooting

### Database Issues

**Port 5432 already in use:**
```bash
# Check what's using the port
lsof -i :5432

# Stop other postgres containers
docker stop <container_name>

# Then start mira-postgres
docker start mira-postgres
```

**Database connection refused:**
```bash
# Check if container is running
docker ps | grep mira-postgres

# Check container logs
docker logs mira-postgres
```

### Backend Issues

**"No module named 'matplotlib'" or similar:**
```bash
cd backend
source .venv/bin/activate
pip install matplotlib scikit-learn google-generativeai
```

**bcrypt ValueError (password too long):**
```bash
pip install bcrypt==4.0.1
```

### Frontend Issues

**"No development build installed":**
The app uses native modules and needs a development build:
```bash
# Build with EAS
eas build --profile development --platform ios
```

**Port 8081 already in use:**
```bash
# Kill existing Metro process
lsof -ti:8081 | xargs kill -9

# Or use a different port
npx expo start --port 8082
```

**Can't connect from physical device:**
1. Verify you're on the same WiFi network
2. Check your local IP: `ipconfig getifaddr en0`
3. Ensure firewall allows connections on port 8000 and 8081
4. Try pinging your computer from another device

### LiveKit Issues

**Agent not connecting:**
```bash
# Check LiveKit environment
cat livekit/.env | grep LIVEKIT

# Verify agent is running
ps aux | grep agent.py
```

**TTS "sample_rate and num_channels don't match":**
The audio source in `livekit/agent.py` should be 48kHz:
```python
audio_source = rtc.AudioSource(48000, 1)  # 48kHz mono
```

### iOS Simulator Limitations

The iOS Simulator **cannot access**:
- Camera (returns black/blank)
- Microphone (no audio input)

For testing these features, you **must use a physical iOS device**.

---

## API Endpoints Reference

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check |
| `/auth/register` | POST | Register new user |
| `/auth/login` | POST | Login user |
| `/auth/refresh` | POST | Refresh JWT token |
| `/closet/items` | GET | Get user's closet items |
| `/closet/add` | POST | Add item to closet |
| `/closet/items/{id}` | DELETE | Remove item from closet |
| `/outfits/generate` | POST | Generate outfit recommendation |
| `/livekit/token` | POST | Get LiveKit room token |

All endpoints except `/auth/*` and `/health` require `Authorization: Bearer <token>` header.

> **Note**: The table above shows key endpoints for getting started. The full backend has 16 route files covering auth, closet, outfits, conversation, livekit, waitlist, style_signals, and more. See `backend/api/routes/` for the complete list.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                    iOS App (Expo/React Native)                   │
│                         Port: 8081                               │
│                                                                  │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────┐   │
│  │   Camera     │  │  Voice UI    │  │   Closet/Outfits    │   │
│  │   Capture    │  │  (LiveKit)   │  │   Management        │   │
│  └──────────────┘  └──────────────┘  └──────────────────────┘   │
└─────────────────────┬───────────────────┬───────────────────────┘
                      │ REST API          │ WebRTC
                      ▼                   ▼
┌─────────────────────────────────┐    ┌──────────────────────────┐
│       FastAPI Backend           │    │    LiveKit Cloud         │
│          Port: 8000             │    │  (WebRTC Infrastructure) │
│                                 │    │                          │
│  ┌─────────┐ ┌─────────────┐   │    │  ┌────────────────────┐  │
│  │  Auth   │ │   Closet    │   │    │  │   Voice Agent      │  │
│  │ Routes  │ │   Routes    │   │    │  │   (Deepgram STT    │  │
│  └─────────┘ └─────────────┘   │    │  │    + OpenAI TTS)   │  │
│  ┌─────────────────────────┐   │    │  └────────────────────┘  │
│  │   Outfit Generation     │   │    │                          │
│  │   (GPT-4V Scoring)      │   │    └──────────────────────────┘
│  └─────────────────────────┘   │
└─────────────────┬───────────────┘
                  │
    ┌─────────────┼─────────────┐
    ▼             ▼             ▼
┌───────────┐ ┌───────────┐ ┌───────────┐
│PostgreSQL │ │  OpenAI   │ │SegFormer  │
│+ pgvector │ │  GPT-4V   │ │FashionCLIP│
│Port: 5432 │ │           │ │           │
└───────────┘ └───────────┘ └───────────┘
```

### Data Flow

1. **Add Item:** Camera → SegFormer segmentation → FashionCLIP embedding → GPT-4V analysis → PostgreSQL
2. **Generate Outfit:** Query pgvector → Filter by criteria → GPT-4V scoring → Return top 3
3. **Voice Interaction:** Microphone → LiveKit → Deepgram STT → GPT-4 → OpenAI TTS → Speaker

---

## Environment Files Summary

| File | Purpose |
|------|---------|
| `backend/.env` | Database, API keys, JWT config |
| `frontend/.env` | API URL, LiveKit URL |
| `livekit/.env` | LiveKit credentials, STT/TTS API keys |

---

## Ports Summary

| Service | Port | Protocol |
|---------|------|----------|
| PostgreSQL | 5432 | TCP |
| FastAPI Backend | 8000 | HTTP |
| Expo Metro | 8081 | HTTP |
| LiveKit Cloud | 443 | WSS |
