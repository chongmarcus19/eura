#!/bin/bash

# Mira Mart - Start Script
# Starts Flask backend (5001) and Vite frontend (3000) with auto-generated auth token

set -e

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Get the directory where this script is located
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
BACKEND_PORT=5001
FRONTEND_PORT=3000
MAIN_BACKEND_URL="http://localhost:8000"

echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Starting Mira Mart${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

# Check if main Mira backend is running
echo -e "${YELLOW}[1/5]${NC} Checking main backend at $MAIN_BACKEND_URL..."
if ! curl -s --connect-timeout 2 "$MAIN_BACKEND_URL/health" > /dev/null 2>&1; then
    echo -e "${RED}✗ Main Mira backend is not running on port 8000${NC}"
    echo -e "${YELLOW}  Please start the main backend first with: cd backend && uvicorn api.main:app${NC}"
    exit 1
fi
echo -e "${GREEN}✓ Main backend is running${NC}"
echo ""

# Kill any existing processes on required ports
echo -e "${YELLOW}[2/5]${NC} Cleaning up existing processes..."
lsof -ti:$BACKEND_PORT 2>/dev/null | xargs kill -9 2>/dev/null || true
lsof -ti:$FRONTEND_PORT 2>/dev/null | xargs kill -9 2>/dev/null || true
sleep 1
echo -e "${GREEN}✓ Ports cleared${NC}"
echo ""

# Start Flask backend
echo -e "${YELLOW}[3/5]${NC} Starting Flask backend on port $BACKEND_PORT..."
cd "$DIR/backend"
export MIRA_BACKEND_URL="$MAIN_BACKEND_URL"
python3 api.py > /tmp/mira_mart_backend.log 2>&1 &
BACKEND_PID=$!

# Wait for backend to be ready with health check
MAX_RETRIES=10
RETRY_COUNT=0
while [ $RETRY_COUNT -lt $MAX_RETRIES ]; do
    if curl -s --connect-timeout 1 "http://localhost:$BACKEND_PORT/health" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Flask backend is ready (PID: $BACKEND_PID)${NC}"
        break
    fi
    RETRY_COUNT=$((RETRY_COUNT + 1))
    if [ $RETRY_COUNT -eq $MAX_RETRIES ]; then
        echo -e "${RED}✗ Flask backend failed to start. Check /tmp/mira_mart_backend.log${NC}"
        tail -10 /tmp/mira_mart_backend.log
        exit 1
    fi
    sleep 1
done
echo ""

# Get auth token
echo -e "${YELLOW}[4/5]${NC} Getting auth token for test user..."
AUTH_TOKEN=$(curl -s -X POST "$MAIN_BACKEND_URL/auth/login" \
    -H "Content-Type: application/json" \
    -d '{"email":"mart_test@mira.app","password":"password123"}' \
    2>/dev/null | grep -o '"accessToken":"[^"]*"' | cut -d'"' -f4)

if [ -z "$AUTH_TOKEN" ]; then
    echo -e "${RED}✗ Failed to get auth token${NC}"
    echo -e "${YELLOW}  Make sure mart_test@mira.app user exists${NC}"
    exit 1
fi
echo -e "${GREEN}✓ Auth token obtained${NC}"
echo ""

# Start Vite frontend
echo -e "${YELLOW}[5/5]${NC} Starting Vite frontend on port $FRONTEND_PORT..."
cd "$DIR/web"
npm run dev > /tmp/mira_mart_frontend.log 2>&1 &
FRONTEND_PID=$!

# Wait for frontend to be ready
sleep 3
if ! lsof -ti:$FRONTEND_PORT > /dev/null 2>&1; then
    echo -e "${RED}✗ Frontend failed to start. Check /tmp/mira_mart_frontend.log${NC}"
    tail -10 /tmp/mira_mart_frontend.log
    exit 1
fi
echo -e "${GREEN}✓ Vite frontend is ready (PID: $FRONTEND_PID)${NC}"
echo ""

# Display success message
clear
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}  ✓ Mira Mart is running!${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo -e "${BLUE}Services:${NC}"
echo -e "  • Flask API:  http://localhost:$BACKEND_PORT"
echo -e "  • Vite Web:   http://localhost:$FRONTEND_PORT"
echo ""
echo -e "${BLUE}Open in your browser:${NC}"
echo -e "${GREEN}http://localhost:$FRONTEND_PORT?token=$AUTH_TOKEN${NC}"
echo ""
echo -e "${YELLOW}Logs:${NC}"
echo -e "  • Backend:  tail -f /tmp/mira_mart_backend.log"
echo -e "  • Frontend: tail -f /tmp/mira_mart_frontend.log"
echo ""
echo -e "${YELLOW}Press Ctrl+C to stop all services${NC}"
echo ""

# Function to cleanup on exit
cleanup() {
    echo ""
    echo -e "${BLUE}Stopping Mira Mart...${NC}"
    kill $BACKEND_PID 2>/dev/null || true
    kill $FRONTEND_PID 2>/dev/null || true
    lsof -ti:$BACKEND_PORT 2>/dev/null | xargs kill -9 2>/dev/null || true
    lsof -ti:$FRONTEND_PORT 2>/dev/null | xargs kill -9 2>/dev/null || true
    echo -e "${GREEN}✓ Stopped${NC}"
    exit 0
}

# Set up trap to cleanup on Ctrl+C
trap cleanup SIGINT SIGTERM

# Keep script running
wait
