#!/bin/bash

# Taste Profile Demo - Startup Script
# Runs database migrations and starts Flask API

set -e

echo "🎨 Starting Taste Profile Demo..."

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

# Check if main backend is running
echo -e "${YELLOW}Checking main backend...${NC}"
if ! curl -s http://localhost:8000/health > /dev/null; then
    echo -e "${RED}❌ Main backend not running on port 8000${NC}"
    echo "Please start the main backend first (cd backend && uvicorn api.main:app --reload)"
    exit 1
fi
echo -e "${GREEN}✓ Main backend is running${NC}"

# Database config
DB_HOST=${DB_HOST:-localhost}
DB_PORT=${DB_PORT:-5432}
DB_NAME=${DB_NAME:-mira_db}
DB_USER=${DB_USER:-postgres}
DB_PASSWORD=${DB_PASSWORD:-mira_db_2025}

# Run migrations
echo -e "${YELLOW}Running database migrations...${NC}"
PGPASSWORD=$DB_PASSWORD psql -h $DB_HOST -p $DB_PORT -U $DB_USER -d $DB_NAME -f backend/schema.sql > /dev/null 2>&1
if [ $? -eq 0 ]; then
    echo -e "${GREEN}✓ Database schema updated${NC}"
else
    echo -e "${RED}❌ Migration failed${NC}"
    exit 1
fi

# Install Python dependencies if needed
if [ ! -d "venv" ]; then
    echo -e "${YELLOW}Creating virtual environment...${NC}"
    python3 -m venv venv
fi

echo -e "${YELLOW}Installing dependencies...${NC}"
source venv/bin/activate
pip install -q -r requirements.txt

# Start Flask API
echo -e "${YELLOW}Starting Flask API on port 5002...${NC}"
python3 backend/api.py &
API_PID=$!

# Wait for API to be ready
sleep 2
if curl -s http://localhost:5002/health > /dev/null; then
    echo -e "${GREEN}✓ API is ready${NC}"
else
    echo -e "${RED}❌ API failed to start${NC}"
    kill $API_PID 2>/dev/null
    exit 1
fi

echo ""
echo -e "${GREEN}✨ Taste Profile Demo is running!${NC}"
echo ""
echo "API: http://localhost:5002/api"
echo "Web: http://localhost:5002"
echo ""
echo "Test user: testuser@mira.app / password123 (67 closet items)"
echo ""
echo "Press Ctrl+C to stop..."
echo ""

# Wait for user interrupt
trap "echo -e '\n${YELLOW}Stopping...${NC}'; kill $API_PID 2>/dev/null; exit 0" INT
wait $API_PID
