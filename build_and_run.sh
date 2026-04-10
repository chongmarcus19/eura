#!/bin/bash

# Mira Build and Run Script
# Manages backend services and iOS builds

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Directories - use relative paths from script location
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$SCRIPT_DIR/backend"
FRONTEND_DIR="$SCRIPT_DIR/frontend"

echo -e "${BLUE}================================================${NC}"
echo -e "${BLUE}     Mira Development Environment Manager${NC}"
echo -e "${BLUE}================================================${NC}"
echo ""

# Function to check if a process is running
is_running() {
    pgrep -f "$1" > /dev/null
}

# Function to clear Python bytecode cache (ensures fresh code on restart)
clear_python_cache() {
    echo -e "${YELLOW}Clearing Python bytecode cache...${NC}"
    find "$BACKEND_DIR" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
    find "$BACKEND_DIR" -type f -name "*.pyc" -delete 2>/dev/null
    echo -e "${GREEN}Python cache cleared${NC}"
}

# Function to start backend server
start_backend() {
    if is_running "uvicorn.*main:app"; then
        echo -e "${YELLOW}Backend server already running${NC}"
        ps aux | grep "uvicorn.*main:app" | grep -v grep
    else
        echo -e "${GREEN}Starting backend server...${NC}"
        cd "$BACKEND_DIR"
        nohup uvicorn api.main:app --host 0.0.0.0 --port 8001 > backend.log 2>&1 &
        sleep 3
        if is_running "uvicorn.*main:app"; then
            echo -e "${GREEN}Backend server started (PID: $(pgrep -f 'uvicorn.*main:app'))${NC}"
        else
            echo -e "${RED}Failed to start backend server${NC}"
            tail -20 backend.log
        fi
    fi
}

# Function to stop backend
stop_backend() {
    if is_running "uvicorn.*main:app"; then
        echo -e "${YELLOW}Stopping backend server...${NC}"
        pkill -f "uvicorn.*main:app"
        for i in {1..10}; do
            if ! is_running "uvicorn.*main:app"; then break; fi
            sleep 0.5
        done
        if is_running "uvicorn.*main:app"; then
            pkill -9 -f "uvicorn.*main:app"
            sleep 1
        fi
        echo -e "${GREEN}Backend server stopped${NC}"
    else
        echo -e "${YELLOW}Backend server not running${NC}"
    fi
}

# Function to check status
check_status() {
    echo -e "${BLUE}Service Status:${NC}"
    echo ""

    if is_running "uvicorn.*main:app"; then
        echo -e "${GREEN}Backend Server: RUNNING${NC}"
        echo "   PID: $(pgrep -f 'uvicorn.*main:app')"
        echo "   URL: http://localhost:8001"
    else
        echo -e "${RED}Backend Server: STOPPED${NC}"
    fi

    echo ""
}

# Function to build iOS app
build_ios() {
    local profile=${1:-preview}
    echo -e "${BLUE}Building iOS app (${profile} profile)...${NC}"
    cd "$FRONTEND_DIR"
    eas build --profile "$profile" --platform ios --non-interactive
}

# Function to build iOS development app (faster)
build_ios_dev() {
    echo -e "${BLUE}Building iOS app (dev-standalone profile)...${NC}"
    cd "$FRONTEND_DIR"
    eas build --profile dev-standalone --platform ios --non-interactive
}

# Function to show logs
show_logs() {
    echo -e "${BLUE}Backend logs (last 50 lines):${NC}"
    tail -50 "$BACKEND_DIR/backend.log"
}

# Main menu
show_menu() {
    echo ""
    echo -e "${BLUE}What would you like to do?${NC}"
    echo "  1) Start backend"
    echo "  2) Stop backend"
    echo "  3) Restart backend"
    echo "  4) Check status"
    echo "  5) Build iOS app (preview)"
    echo "  6) Build iOS app (development - faster)"
    echo "  7) Start backend + Build iOS app"
    echo "  8) Show backend logs"
    echo "  0) Exit"
    echo ""
}

# Parse command line arguments
if [ $# -eq 0 ]; then
    # Interactive mode
    while true; do
        show_menu
        read -p "Enter choice: " choice

        case $choice in
            1)
                start_backend
                check_status
                ;;
            2)
                stop_backend
                ;;
            3)
                stop_backend
                clear_python_cache
                start_backend
                check_status
                ;;
            4)
                check_status
                ;;
            5)
                build_ios
                ;;
            6)
                build_ios_dev
                ;;
            7)
                start_backend
                check_status
                echo ""
                echo -e "${BLUE}Building iOS app...${NC}"
                build_ios
                ;;
            8)
                show_logs
                ;;
            0)
                echo -e "${GREEN}Goodbye!${NC}"
                exit 0
                ;;
            *)
                echo -e "${RED}Invalid choice${NC}"
                ;;
        esac
    done
else
    # Command line mode
    case $1 in
        start)
            start_backend
            check_status
            ;;
        stop)
            stop_backend
            ;;
        restart)
            stop_backend
            clear_python_cache
            start_backend
            check_status
            ;;
        status)
            check_status
            ;;
        build)
            build_ios
            ;;
        build-dev)
            build_ios_dev
            ;;
        logs)
            show_logs
            ;;
        *)
            echo -e "${RED}Unknown command: $1${NC}"
            echo ""
            echo "Usage: $0 [command]"
            echo ""
            echo "Commands:"
            echo "  start     - Start backend"
            echo "  stop      - Stop backend"
            echo "  restart   - Restart backend"
            echo "  status    - Check service status"
            echo "  build     - Build iOS app (preview profile)"
            echo "  build-dev - Build iOS app (development profile - faster)"
            echo "  logs      - Show backend logs"
            echo ""
            echo "Run without arguments for interactive menu."
            exit 1
            ;;
    esac
fi
