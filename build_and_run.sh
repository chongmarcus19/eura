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
LIVEKIT_DIR="$SCRIPT_DIR/livekit"
FRONTEND_DIR="$SCRIPT_DIR/frontend"

echo -e "${BLUE}================================================${NC}"
echo -e "${BLUE}     Mira Development Environment Manager${NC}"
echo -e "${BLUE}================================================${NC}"
echo ""

# Function to check if a process is running
is_running() {
    pgrep -f "$1" > /dev/null
}

# Function to check if LiveKit agent is running (parent or orphaned worker)
is_agent_running() {
    # Check for parent agent.py process
    if pgrep -f "python3.*agent.py" > /dev/null; then
        return 0
    fi
    # Check for orphaned multiprocessing worker spawned from livekit dir
    local found=0
    for pid in $(pgrep -f "multiprocessing.spawn" 2>/dev/null); do
        local cwd=$(readlink -f "/proc/$pid/cwd" 2>/dev/null)
        if [ "$cwd" = "$LIVEKIT_DIR" ]; then
            found=1
            break
        fi
    done
    [ "$found" -eq 1 ] && return 0
    return 1
}

# Get PIDs of all agent-related processes (parent + workers)
get_agent_pids() {
    local pids=""
    # Parent agent.py
    local parent_pids=$(pgrep -f "python3.*agent.py" 2>/dev/null)
    if [ -n "$parent_pids" ]; then
        pids="$parent_pids"
    fi
    # Orphaned multiprocessing workers from livekit dir
    for pid in $(pgrep -f "multiprocessing.spawn" 2>/dev/null) $(pgrep -f "multiprocessing.resource_tracker" 2>/dev/null); do
        local cwd=$(readlink -f "/proc/$pid/cwd" 2>/dev/null)
        if [ "$cwd" = "$LIVEKIT_DIR" ]; then
            pids="$pids $pid"
        fi
    done
    echo "$pids"
}

# Function to clear Python bytecode cache (ensures fresh code on restart)
clear_python_cache() {
    echo -e "${YELLOW}🧹 Clearing Python bytecode cache...${NC}"
    find "$BACKEND_DIR" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
    find "$BACKEND_DIR" -type f -name "*.pyc" -delete 2>/dev/null
    find "$LIVEKIT_DIR" -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
    find "$LIVEKIT_DIR" -type f -name "*.pyc" -delete 2>/dev/null
    echo -e "${GREEN}✅ Python cache cleared${NC}"
}

# Function to start backend server
start_backend() {
    if is_running "uvicorn.*main:app"; then
        echo -e "${YELLOW}⚠️  Backend server already running${NC}"
        ps aux | grep "uvicorn.*main:app" | grep -v grep
    else
        echo -e "${GREEN}🚀 Starting backend server...${NC}"
        cd "$BACKEND_DIR"
        nohup uvicorn api.main:app --host 0.0.0.0 --port 8001 > backend.log 2>&1 &
        sleep 3
        if is_running "uvicorn.*main:app"; then
            echo -e "${GREEN}✅ Backend server started (PID: $(pgrep -f 'uvicorn.*main:app'))${NC}"
        else
            echo -e "${RED}❌ Failed to start backend server${NC}"
            tail -20 backend.log
        fi
    fi
}

# Function to start LiveKit agent
start_agent() {
    if is_agent_running; then
        echo -e "${YELLOW}⚠️  LiveKit agent already running${NC}"
        echo "   PIDs: $(get_agent_pids)"
    else
        echo -e "${GREEN}🎙️  Starting LiveKit agent...${NC}"
        cd "$LIVEKIT_DIR"
        nohup python3 agent.py dev > agent.log 2>&1 &
        sleep 3
        if is_agent_running; then
            echo -e "${GREEN}✅ LiveKit agent started (PIDs: $(get_agent_pids))${NC}"
        else
            echo -e "${RED}❌ Failed to start LiveKit agent${NC}"
            tail -20 agent.log
        fi
    fi
}

# Function to stop services (waits for process to actually die)
stop_backend() {
    if is_running "uvicorn.*main:app"; then
        echo -e "${YELLOW}🛑 Stopping backend server...${NC}"
        pkill -f "uvicorn.*main:app"
        # Wait up to 5 seconds for process to die
        for i in {1..10}; do
            if ! is_running "uvicorn.*main:app"; then break; fi
            sleep 0.5
        done
        # Force kill if still alive
        if is_running "uvicorn.*main:app"; then
            pkill -9 -f "uvicorn.*main:app"
            sleep 1
        fi
        echo -e "${GREEN}✅ Backend server stopped${NC}"
    else
        echo -e "${YELLOW}⚠️  Backend server not running${NC}"
    fi
}

stop_agent() {
    if is_agent_running; then
        echo -e "${YELLOW}🛑 Stopping LiveKit agent...${NC}"
        local pids=$(get_agent_pids)
        echo "   Killing PIDs: $pids"
        # Graceful kill first
        for pid in $pids; do
            kill "$pid" 2>/dev/null
        done
        # Wait up to 5 seconds for processes to die
        for i in {1..10}; do
            if ! is_agent_running; then break; fi
            sleep 0.5
        done
        # Force kill if still alive
        if is_agent_running; then
            for pid in $(get_agent_pids); do
                kill -9 "$pid" 2>/dev/null
            done
            sleep 1
        fi
        echo -e "${GREEN}✅ LiveKit agent stopped${NC}"
    else
        echo -e "${YELLOW}⚠️  LiveKit agent not running${NC}"
    fi
}

# Function to check status
check_status() {
    echo -e "${BLUE}📊 Service Status:${NC}"
    echo ""
    
    if is_running "uvicorn.*main:app"; then
        echo -e "${GREEN}✅ Backend Server: RUNNING${NC}"
        echo "   PID: $(pgrep -f 'uvicorn.*main:app')"
        echo "   URL: http://203.0.113.10:8001"
    else
        echo -e "${RED}❌ Backend Server: STOPPED${NC}"
    fi
    
    echo ""
    
    if is_agent_running; then
        echo -e "${GREEN}✅ LiveKit Agent: RUNNING${NC}"
        echo "   PIDs: $(get_agent_pids)"
    else
        echo -e "${RED}❌ LiveKit Agent: STOPPED${NC}"
    fi
    
    echo ""
}

# Function to build iOS app
build_ios() {
    local profile=${1:-preview}
    echo -e "${BLUE}📱 Building iOS app (${profile} profile)...${NC}"
    cd "$FRONTEND_DIR"
    eas build --profile "$profile" --platform ios --non-interactive
}

# Function to build iOS development app (faster)
build_ios_dev() {
    echo -e "${BLUE}📱 Building iOS app (dev-standalone profile)...${NC}"
    cd "$FRONTEND_DIR"
    eas build --profile dev-standalone --platform ios --non-interactive
}

# Function to show logs
show_logs() {
    local service=$1
    case $service in
        backend)
            echo -e "${BLUE}📋 Backend logs (last 50 lines):${NC}"
            tail -50 "$BACKEND_DIR/backend.log"
            ;;
        agent)
            echo -e "${BLUE}📋 LiveKit agent logs (last 50 lines):${NC}"
            tail -50 "$LIVEKIT_DIR/agent.log"
            ;;
        *)
            echo -e "${RED}Unknown service: $service${NC}"
            echo "Use: backend or agent"
            ;;
    esac
}

# Main menu
show_menu() {
    echo ""
    echo -e "${BLUE}What would you like to do?${NC}"
    echo "  1) Start all services (backend + agent)"
    echo "  2) Stop all services"
    echo "  3) Restart all services"
    echo "  4) Check status"
    echo "  5) Build iOS app (preview)"
    echo "  6) Build iOS app (development - faster)"
    echo "  7) Start services + Build iOS app"
    echo "  8) Start services + Build iOS dev app"
    echo "  9) Show backend logs"
    echo " 10) Show agent logs"
    echo " 11) Start backend only"
    echo " 12) Start agent only"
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
                start_agent
                check_status
                ;;
            2)
                stop_backend
                stop_agent
                ;;
            3)
                stop_backend
                stop_agent
                clear_python_cache
                start_backend
                start_agent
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
                start_agent
                check_status
                echo ""
                echo -e "${BLUE}Building iOS app...${NC}"
                build_ios
                ;;
            8)
                start_backend
                start_agent
                check_status
                echo ""
                echo -e "${BLUE}Building iOS dev app...${NC}"
                build_ios_dev
                ;;
            9)
                show_logs backend
                ;;
            10)
                show_logs agent
                ;;
            11)
                start_backend
                check_status
                ;;
            12)
                start_agent
                check_status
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
            start_agent
            check_status
            ;;
        stop)
            stop_backend
            stop_agent
            ;;
        restart)
            stop_backend
            stop_agent
            clear_python_cache
            start_backend
            start_agent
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
        full)
            start_backend
            start_agent
            check_status
            echo ""
            echo -e "${BLUE}Building iOS app...${NC}"
            build_ios
            ;;
        logs)
            if [ -z "$2" ]; then
                echo -e "${RED}Specify service: backend or agent${NC}"
                exit 1
            fi
            show_logs "$2"
            ;;
        *)
            echo -e "${RED}Unknown command: $1${NC}"
            echo ""
            echo "Usage: $0 [command]"
            echo ""
            echo "Commands:"
            echo "  start     - Start all services"
            echo "  stop      - Stop all services"
            echo "  restart   - Restart all services"
            echo "  status    - Check service status"
            echo "  build     - Build iOS app (preview profile)"
            echo "  build-dev - Build iOS app (development profile - faster)"
            echo "  full      - Start services + build iOS app"
            echo "  logs      - Show logs (usage: logs backend|agent)"
            echo ""
            echo "Run without arguments for interactive menu."
            exit 1
            ;;
    esac
fi
