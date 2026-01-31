#!/bin/bash

# Reverse Search Demo Startup Script
# Quick launcher for testing reverse visual search

echo "=================================="
echo "🔍 Reverse Search Demo"
echo "=================================="
echo ""

# Kill any existing process on port 8055
echo "🔪 Checking for existing processes on port 8055..."
if lsof -ti:8055 > /dev/null 2>&1; then
    echo "   Found process on port 8055, killing it..."
    kill -9 $(lsof -ti:8055) 2>/dev/null || true
    sleep 1
fi

echo ""

# Load .env file if it exists
if [ -f ".env" ]; then
    echo "📄 Loading .env file..."
    export $(grep -v '^#' .env | grep -v '^$' | xargs)
fi

# Check for SERPAPI_KEY
if [ -z "$SERPAPI_KEY" ]; then
    echo "⚠️  WARNING: SERPAPI_KEY environment variable not set!"
    echo ""
    echo "To use reverse search, you need a SerpAPI key:"
    echo "  1. Get a free key at: https://serpapi.com/users/sign_up"
    echo "  2. Set it: export SERPAPI_KEY=your_key_here"
    echo "  3. Or add to .env file"
    echo ""
    read -p "Continue anyway? (y/n) " -n 1 -r
    echo ""
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# Check Python dependencies
echo "📦 Checking dependencies..."
python3 -c "import fastapi, uvicorn" 2>/dev/null
if [ $? -ne 0 ]; then
    echo "❌ FastAPI not installed"
    echo "Installing: pip install fastapi uvicorn python-multipart"
    pip install fastapi uvicorn python-multipart
fi

# Start the server
echo ""
echo "🚀 Starting demo server..."
echo "   URL: http://localhost:8055"
echo "   Press Ctrl+C to stop"
echo ""

cd "$(dirname "$0")"
python3 backend/scripts/reverse_search_demo.py
