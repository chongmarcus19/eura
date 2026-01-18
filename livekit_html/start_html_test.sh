#!/bin/bash

# =============================================================================
# MIRA HTML Testing Startup Script
# =============================================================================
# This script starts all required services for testing MIRA with the HTML client.
# The agent behaves exactly the same as the original livekit/agent.py with full
# voice capabilities (Deepgram STT, OpenAI TTS, Silero VAD).
#
# Services started:
# 1. Backend API (port 8080) - Main MIRA backend
# 2. Token Server (port 8000) - LiveKit JWT token generation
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

# Get token server port from env or default to 8000
TOKEN_SERVER_PORT=${TOKEN_SERVER_PORT:-8000}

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
    
    [ ! -z "$BACKEND_PID" ] && kill $BACKEND_PID 2>/dev/null || true
    [ ! -z "$TOKEN_PID" ] && kill $TOKEN_PID 2>/dev/null || true
    [ ! -z "$AGENT_PID" ] && kill $AGENT_PID 2>/dev/null || true
    
    pkill -f "uvicorn.*api.main:app" 2>/dev/null || true
    pkill -f "token_server.py" 2>/dev/null || true
    pkill -f "livekit_html.*agent.py" 2>/dev/null || true
    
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
echo "  - Backend API: http://localhost:8080"
echo "  - Token Server: http://localhost:$TOKEN_SERVER_PORT"
echo "  - Voice Agent: Full STT/TTS/VAD capabilities"
echo "  - HTML Client: http://localhost:$TOKEN_SERVER_PORT/client"
echo ""
echo "============================================================================="
echo ""

# Clean logs
rm -f "$BACKEND_LOG" "$TOKEN_LOG" "$AGENT_LOG"

# Kill ALL existing MIRA processes first (VERY aggressive cleanup)
echo -e "${YELLOW}Stopping any existing MIRA services (checking system-wide)...${NC}"

# First, check if any processes exist
EXISTING_PROCESSES=$(ps aux | grep -E "agent.py.*dev|uvicorn.*api.main|token_server.py" | grep -v grep | wc -l)
if [ $EXISTING_PROCESSES -gt 0 ]; then
    echo -e "${YELLOW}Found $EXISTING_PROCESSES existing MIRA processes, killing them...${NC}"
    ps aux | grep -E "agent.py.*dev|uvicorn.*api.main|token_server.py" | grep -v grep | awk '{print $2}' | xargs -r echo "  PIDs:"
    
    # Kill with -9 to ensure they die
    pkill -9 -f "agent.py.*dev" 2>/dev/null || true
    pkill -9 -f "uvicorn.*api.main:app" 2>/dev/null || true
    pkill -9 -f "token_server.py" 2>/dev/null || true
    sleep 3
    
    # Verify they're dead
    REMAINING=$(ps aux | grep -E "agent.py.*dev|uvicorn.*api.main|token_server.py" | grep -v grep | wc -l)
    if [ $REMAINING -gt 0 ]; then
        echo -e "${RED}Warning: $REMAINING processes still running!${NC}"
        ps aux | grep -E "agent.py.*dev|uvicorn.*api.main|token_server.py" | grep -v grep
        echo -e "${YELLOW}Attempting force kill with sudo...${NC}"
        sudo pkill -9 -f "agent.py.*dev" 2>/dev/null || true
        sudo pkill -9 -f "uvicorn.*api.main:app" 2>/dev/null || true
        sudo pkill -9 -f "token_server.py" 2>/dev/null || true
        sleep 2
    fi
else
    echo -e "${GREEN}No existing MIRA processes found${NC}"
fi

# Double-check ports are free
if check_port 8080; then
    echo -e "${YELLOW}Port 8080 still in use, force killing...${NC}"
    fuser -k 8080/tcp 2>/dev/null || true
    sleep 1
fi

if check_port 8000; then
    echo -e "${YELLOW}Port 8000 still in use, force killing...${NC}"
    fuser -k 8000/tcp 2>/dev/null || true
    sleep 1
fi

# Start Backend
echo -e "${BLUE}Starting Backend API...${NC}"
cd "$BACKEND_DIR"
python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8080 > "$BACKEND_LOG" 2>&1 &
BACKEND_PID=$!
echo "Backend PID: $BACKEND_PID"

wait_for_service "http://localhost:8080/health" "Backend API" || {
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
PYTHONUNBUFFERED=1 LIVEKIT_LOG_LEVEL=info stdbuf -oL -eL python3 -u agent.py dev 2>&1 | tee -a "$AGENT_LOG" &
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

# Critical: Verify ONLY ONE agent is running (catches duplicate processes)
AGENT_COUNT=$(ps aux | grep -E "python.*agent.py.*dev" | grep -v grep | wc -l)
if [ $AGENT_COUNT -gt 1 ]; then
    echo ""
    echo -e "${RED}⚠️  WARNING: Multiple agents detected ($AGENT_COUNT running)!${NC}"
    echo -e "${RED}This will cause logs to not appear as agents compete for connections.${NC}"
    echo ""
    echo "Running agents:"
    ps aux | grep -E "python.*agent.py.*dev" | grep -v grep
    echo ""
    echo -e "${YELLOW}Killing all agents and restarting...${NC}"
    pkill -9 -f "agent.py.*dev"
    sleep 2
    
    # Restart agent
    cd "$SCRIPT_DIR"
    PYTHONUNBUFFERED=1 LIVEKIT_LOG_LEVEL=info stdbuf -oL -eL python3 -u agent.py dev 2>&1 | tee -a "$AGENT_LOG" &
    AGENT_PID=$!
    sleep 3
    
    # Re-check
    AGENT_COUNT=$(ps aux | grep -E "python.*agent.py.*dev" | grep -v grep | wc -l)
    if [ $AGENT_COUNT -ne 1 ]; then
        echo -e "${RED}Still have $AGENT_COUNT agents! Manual cleanup required.${NC}"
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
echo "Next steps:"
echo "  1. Open HTML client in browser (IMPORTANT: Use HTTP, not file://):"
echo "     http://localhost:$TOKEN_SERVER_PORT/client"
echo ""
echo "  2. Click 'Connect to MIRA' to join the room"
echo ""
echo "  3. Test features:"
echo "     - Voice conversation with MIRA"
echo "     - Upload photos for virtual try-on"
echo "     - Add items to closet"
echo "     - Visualize outfits"
echo ""
echo "Logs:"
echo "  Backend:      tail -f $BACKEND_LOG"
echo "  Token Server: tail -f $TOKEN_LOG"
echo "  Agent:        tail -f $AGENT_LOG"
echo ""
echo "Press CTRL+C to stop all services"
echo "============================================================================="
echo ""
echo "📺 Conversation Log (your input and MIRA's responses will appear below):"
echo ""

# Follow agent log with unbuffered tail and grep
# Show all important logs: user speech, MIRA responses, connections, errors, and agent status
stdbuf -oL tail -f "$AGENT_LOG" | stdbuf -oL grep --line-buffered -E "USER SAID|MIRA SAYS|===|👤 PARTICIPANT|Speech (started|ended)|Processing with MiraController|VOICE AGENT|READY|⏳|Waiting|🚀|✓|❌|ERROR|WARN" || cat "$AGENT_LOG"
