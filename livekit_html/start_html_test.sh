#!/bin/bash

# =============================================================================
# MIRA HTML Testing Startup Script
# =============================================================================
# This script starts all required services for testing MIRA with the HTML client.
# The agent behaves exactly the same as the original livekit/agent.py with full
# voice capabilities (Deepgram STT, OpenAI TTS, Silero VAD).
#
# Services started:
# 1. Backend API (port from .env, default 8080) - Main MIRA backend
# 2. Token Server (port from .env, default 8765) - LiveKit JWT token generation
# 3. Voice Agent - Full-featured agent with STT/TTS/VAD
#
# Usage:
#   ./start_html_test.sh
#
# Press CTRL+C to stop all services
# =============================================================================

set -e

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
BACKEND_DIR="$PROJECT_ROOT/backend"

# Load environment variables EARLY (needed for TOKEN_SERVER_PORT)
if [ -f "$SCRIPT_DIR/.env" ]; then
    export $(cat "$SCRIPT_DIR/.env" | grep -v '^#' | xargs)
fi

# Get ports from env or use defaults
TOKEN_SERVER_PORT=${TOKEN_SERVER_PORT:-8765}
BACKEND_PORT=${BACKEND_PORT:-8080}

# Log files
BACKEND_LOG="$SCRIPT_DIR/backend.log"
TOKEN_LOG="$SCRIPT_DIR/token_server.log"
AGENT_LOG="$SCRIPT_DIR/agent.log"

# PIDs
BACKEND_PID=""
TOKEN_PID=""
AGENT_PID=""

# Cleanup function
cleanup() {
    echo ""
    echo -e "${YELLOW}Shutting down services...${NC}"
    
    # Kill by PID first with SIGKILL (-9) to ensure immediate termination
    [ ! -z "$BACKEND_PID" ] && kill -9 $BACKEND_PID 2>/dev/null || true
    [ ! -z "$TOKEN_PID" ] && kill -9 $TOKEN_PID 2>/dev/null || true
    [ ! -z "$AGENT_PID" ] && kill -9 $AGENT_PID 2>/dev/null || true
    
    # Also kill by pattern to catch any child processes
    pkill -9 -f "uvicorn.*api.main:app" 2>/dev/null || true
    pkill -9 -f "token_server.py" 2>/dev/null || true
    pkill -9 -f "agent.py.*dev" 2>/dev/null || true
    pkill -9 -f "python.*agent.py" 2>/dev/null || true
    
    sleep 1
    echo -e "${GREEN}All services stopped${NC}"
    exit 0
}

trap cleanup SIGINT SIGTERM

# Check port function
check_port() {
    lsof -i:$1 >/dev/null 2>&1
}

# Wait for service
wait_for_service() {
    local url=$1
    local name=$2
    local max_attempts=20
    local attempt=0
    
    echo -e "${BLUE}Waiting for $name...${NC}"
    while [ $attempt -lt $max_attempts ]; do
        if curl -s -o /dev/null -w "%{http_code}" $url 2>/dev/null | grep -q "200"; then
            echo -e "${GREEN}✓ $name ready${NC}"
            return 0
        fi
        attempt=$((attempt + 1))
        sleep 1
    done
    
    echo -e "${RED}✗ $name failed to start${NC}"
    return 1
}

# Print header
echo "============================================================================="
echo "  MIRA HTML Testing Environment"
echo "============================================================================="
echo ""
echo "Services:"
echo "  - Backend API: http://localhost:$BACKEND_PORT"
echo "  - Token Server: http://localhost:$TOKEN_SERVER_PORT"
echo "  - Voice Agent: Full STT/TTS/VAD capabilities"
echo "  - HTML Client: http://localhost:$TOKEN_SERVER_PORT/client"
echo ""
echo "============================================================================="
echo ""

# Clean logs
rm -f "$BACKEND_LOG" "$TOKEN_LOG" "$AGENT_LOG"

# Kill only THIS user's MIRA processes (by directory and port)
echo -e "${YELLOW}Stopping existing services for this developer (${DEVELOPER_NAME:-default})...${NC}"

# Kill token server on THIS specific port only
if lsof -ti:$TOKEN_SERVER_PORT > /dev/null 2>&1; then
    TOKEN_PIDS=$(lsof -ti:$TOKEN_SERVER_PORT)
    echo -e "${YELLOW}  Killing token server on port $TOKEN_SERVER_PORT (PIDs: $TOKEN_PIDS)${NC}"
    kill -9 $TOKEN_PIDS 2>/dev/null || true
fi

# Kill ALL agent.py processes system-wide (prevents other Mira agents from competing for sessions)
ALL_AGENT_PIDS=$(pgrep -f "agent.py" 2>/dev/null | grep -v "^$$" || true)
if [ ! -z "$ALL_AGENT_PIDS" ]; then
    for apid in $ALL_AGENT_PIDS; do
        agent_cwd=$(readlink /proc/$apid/cwd 2>/dev/null || echo "unknown")
        echo -e "${YELLOW}  Killing agent.py (PID: $apid, dir: $agent_cwd)${NC}"
    done
    echo "$ALL_AGENT_PIDS" | xargs -r kill -9 2>/dev/null || true
else
    echo -e "${GREEN}  No existing agent.py processes found${NC}"
fi

# Kill orphaned LiveKit worker processes (spawn_main) from any livekit/ directory
# These survive parent agent.py kills and keep answering LiveKit jobs with old code
ROGUE_WORKERS=$(ps aux | grep "spawn_main" | grep -v grep | awk '{print $2}' | while read wpid; do
    wcwd=$(readlink /proc/$wpid/cwd 2>/dev/null || echo "")
    # Kill any worker NOT from our livekit_html directory
    if [ -n "$wcwd" ] && echo "$wcwd" | grep -q "livekit" && ! echo "$wcwd" | grep -q "livekit_html"; then
        echo "$wpid"
    fi
done || true)
if [ ! -z "$ROGUE_WORKERS" ]; then
    echo -e "${YELLOW}  Killing orphaned livekit/ workers: $ROGUE_WORKERS${NC}"
    echo "$ROGUE_WORKERS" | xargs -r kill -9 2>/dev/null || true
    sleep 0.5
else
    echo -e "${GREEN}  No orphaned livekit/ workers found${NC}"
fi

# Kill backend processes running from THIS project's backend directory
BACKEND_PIDS=$(lsof +D "$BACKEND_DIR" 2>/dev/null | grep "python.*uvicorn" | awk '{print $2}' | sort -u)
if [ ! -z "$BACKEND_PIDS" ]; then
    echo -e "${YELLOW}  Killing backend from this directory (PIDs: $BACKEND_PIDS)${NC}"
    echo "$BACKEND_PIDS" | xargs -r kill -9 2>/dev/null || true
fi

sleep 2

# Verify cleanup
REMAINING=$(ps aux | grep -E "agent.py.*dev|uvicorn.*api.main|token_server.py" | grep "$SCRIPT_DIR\|$BACKEND_DIR\|:$TOKEN_SERVER_PORT" | grep -v grep | wc -l)
if [ "$REMAINING" -gt 0 ]; then
    echo -e "${YELLOW}  Warning: Some processes may still be running${NC}"
else
    echo -e "${GREEN}  ✓ Cleanup complete${NC}"
fi

# Double-check ports are free
if check_port $BACKEND_PORT; then
    echo -e "${YELLOW}Port $BACKEND_PORT still in use, force killing...${NC}"
    fuser -k $BACKEND_PORT/tcp 2>/dev/null || true
    sleep 1
fi

if check_port $TOKEN_SERVER_PORT; then
    echo -e "${YELLOW}Port $TOKEN_SERVER_PORT still in use, force killing...${NC}"
    fuser -k ${TOKEN_SERVER_PORT}/tcp 2>/dev/null || true
    sleep 1
fi

# Start Backend
echo -e "${BLUE}Starting Backend API...${NC}"
cd "$BACKEND_DIR"
python3 -m uvicorn api.main:app --host 0.0.0.0 --port $BACKEND_PORT > "$BACKEND_LOG" 2>&1 &
BACKEND_PID=$!
echo "Backend PID: $BACKEND_PID"

wait_for_service "http://localhost:$BACKEND_PORT/health" "Backend API" || {
    echo -e "${RED}Backend failed. Check: $BACKEND_LOG${NC}"
    cleanup
}

# Start Token Server
echo ""
echo -e "${BLUE}Starting Token Server...${NC}"
cd "$SCRIPT_DIR"
python3 token_server.py > "$TOKEN_LOG" 2>&1 &
TOKEN_PID=$!
echo "Token Server PID: $TOKEN_PID"

wait_for_service "http://localhost:$TOKEN_SERVER_PORT/health" "Token Server" || {
    echo -e "${RED}Token server failed. Check: $TOKEN_LOG${NC}"
    cleanup
}

# Start Agent
echo ""
echo -e "${BLUE}Starting Voice Agent...${NC}"
cd "$SCRIPT_DIR"
# Force unbuffered output and verbose logging
# Write directly to log file (backgrounded) so we can capture the Python PID correctly
PYTHONUNBUFFERED=1 LIVEKIT_LOG_LEVEL=info stdbuf -oL -eL python3 -u agent.py dev >> "$AGENT_LOG" 2>&1 &
AGENT_PID=$!
echo "Agent PID: $AGENT_PID"

# Wait a bit for agent to initialize
sleep 3

# Check if agent is running
if ps -p $AGENT_PID > /dev/null; then
    echo -e "${GREEN}✓ Agent started${NC}"
else
    echo -e "${RED}✗ Agent failed to start. Check: $AGENT_LOG${NC}"
    cleanup
fi

# Critical: Verify ONLY ONE agent is running from THIS directory (catches duplicate processes)
AGENT_PIDS_IN_DIR=$(lsof +D "$SCRIPT_DIR" 2>/dev/null | grep "python.*agent.py" | awk '{print $2}' | sort -u)
if [ -n "$AGENT_PIDS_IN_DIR" ]; then
    AGENT_COUNT=$(echo "$AGENT_PIDS_IN_DIR" | wc -l | tr -d ' ')
else
    AGENT_COUNT=0
fi

if [ "$AGENT_COUNT" -gt 1 ]; then
    echo ""
    echo -e "${RED}⚠️  WARNING: Multiple agents detected in this directory ($AGENT_COUNT running)!${NC}"
    echo -e "${RED}This will cause logs to not appear as agents compete for connections.${NC}"
    echo ""
    echo "Running agents from $SCRIPT_DIR:"
    if [ -n "$AGENT_PIDS_IN_DIR" ]; then
        ps -p "$(echo "$AGENT_PIDS_IN_DIR" | tr '\n' ',')" -o pid,cmd | grep agent.py || true
    fi
    echo ""
    echo -e "${YELLOW}Killing all agents from this directory and restarting...${NC}"
    echo "$AGENT_PIDS_IN_DIR" | xargs -r kill -9
    sleep 2
    
    # Restart agent
    cd "$SCRIPT_DIR"
    PYTHONUNBUFFERED=1 LIVEKIT_LOG_LEVEL=info stdbuf -oL -eL python3 -u agent.py dev >> "$AGENT_LOG" 2>&1 &
    AGENT_PID=$!
    sleep 3
    
    # Re-check in this directory only
    AGENT_PIDS_IN_DIR=$(lsof +D "$SCRIPT_DIR" 2>/dev/null | grep "python.*agent.py" | awk '{print $2}' | sort -u)
    if [ -n "$AGENT_PIDS_IN_DIR" ]; then
        AGENT_COUNT=$(echo "$AGENT_PIDS_IN_DIR" | wc -l | tr -d ' ')
    else
        AGENT_COUNT=0
    fi
    if [ "$AGENT_COUNT" -ne 1 ]; then
        echo -e "${RED}Still have $AGENT_COUNT agents in this directory! Manual cleanup required.${NC}"
        cleanup
    fi
    echo -e "${GREEN}✓ Now running with single agent (PID: $AGENT_PID)${NC}"
fi

# Success
echo ""
echo "============================================================================="
echo -e "${GREEN}✓ All services running!${NC}"
echo "============================================================================="
echo ""
echo -e "${BLUE}Open this URL in your browser:${NC}"
echo ""
echo -e "   ${GREEN}http://localhost:$TOKEN_SERVER_PORT/client?port=$TOKEN_SERVER_PORT&api_port=$BACKEND_PORT${NC}"
echo ""
echo "⏳ Waiting for agent to register with LiveKit Cloud (~15 seconds)..."
echo "   (You'll see a clear ✅ AGENT READY message when you can connect)"
echo "============================================================================="
echo ""

# Follow agent log with unbuffered tail and grep
# Show all important logs: user speech, MIRA responses, connections, errors, and agent status
stdbuf -oL tail -f "$AGENT_LOG" | stdbuf -oL grep --line-buffered -E "USER SAID|MIRA:|===|👤 PARTICIPANT|Speech (started|ended)|Processing with MiraController|VOICE AGENT|READY|⏳|Waiting|🚀|✓|❌|ERROR|WARN" || cat "$AGENT_LOG"
