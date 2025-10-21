#!/bin/bash
# Startup script for Mira EC2 Segmentation API Server

echo "🚀 Starting Mira EC2 Segmentation API Server"
echo "=============================================="

# Navigate to the correct directory
cd /home/ubuntu

# Activate virtual environment
echo "🔧 Activating virtual environment..."
source /home/ubuntu/mira_env/bin/activate

# Load environment variables
if [ -f /home/ubuntu/.env ]; then
    echo "📋 Loading environment variables..."
    export $(cat /home/ubuntu/.env | grep -v '^#' | xargs)
fi

# Check dependencies
echo "📦 Checking dependencies..."
python -c "import flask, torch, cv2, numpy, transformers; print('✅ All dependencies available')" || {
    echo "❌ Missing dependencies. Please install requirements."
    exit 1
}

# Start the server
echo "🌐 Starting Flask server on port 5000..."
echo "📡 API endpoint: http://0.0.0.0:5000/segment"
echo "💚 Health check: http://0.0.0.0:5000/health"
echo ""
echo "Press Ctrl+C to stop the server"
echo ""

python segmentation_api_server.py