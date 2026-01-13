#!/bin/bash

# Mira Mart - Start Script
# Starts both backend API and frontend dev server

set -e

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Get the directory where this script is located
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

echo -e "${BLUE}Starting Mira Mart...${NC}"

# Kill any existing processes on ports 5001 and 3000
lsof -ti:5001 | xargs kill -9 2>/dev/null || true
lsof -ti:3000 | xargs kill -9 2>/dev/null || true

# Start Flask backend in background
echo "Starting backend API..."
cd "$DIR/backend"
nohup python3 api.py > /dev/null 2>&1 &
BACKEND_PID=$!

# Wait for backend to be ready
sleep 2

# Start Vite frontend in background
echo "Starting frontend..."
cd "$DIR/web"
nohup npm run dev > /dev/null 2>&1 &
FRONTEND_PID=$!

# Wait for frontend to be ready
sleep 3

# Clear screen and show only the important info
clear
echo -e "${GREEN}✓ Mira Mart is running!${NC}"
echo ""
echo -e "Open in your browser:"
echo -e "${BLUE}http://localhost:3000${NC}"
echo ""
echo "Press Ctrl+C to stop"

# Function to cleanup on exit
cleanup() {
    echo -e "\n${BLUE}Stopping Mira Mart...${NC}"
    kill $BACKEND_PID 2>/dev/null || true
    kill $FRONTEND_PID 2>/dev/null || true
    lsof -ti:5001 | xargs kill -9 2>/dev/null || true
    lsof -ti:3000 | xargs kill -9 2>/dev/null || true
    echo "Stopped."
    exit 0
}

# Set up trap to cleanup on Ctrl+C
trap cleanup SIGINT SIGTERM

# Keep script running
wait
