FROM python:3.11-slim

WORKDIR /app

# Install system dependencies for opencv, mediapipe, etc.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0t64 \
    libsm6 \
    libxrender1 \
    libxext6 \
    && rm -rf /var/lib/apt/lists/*

# Install CPU-only PyTorch first (saves ~1.5GB vs CUDA version).
# Pin the exact torch/torchvision pair (matches the dev environment). Unpinned
# `torch torchvision` now backtracks across the freshly-released torch 2.12 /
# torchvision pairings and fails to resolve (ResolutionImpossible). The CPU index
# hosts these +cpu cp311 wheels and a compatible typing-extensions, so --index-url
# is sufficient and keeps the build CPU-only.
RUN pip install --no-cache-dir \
    torch==2.11.0+cpu torchvision==0.26.0+cpu \
    --index-url https://download.pytorch.org/whl/cpu

# Copy and install requirements
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the backend code
COPY . .
# Railway sets PORT dynamically
EXPOSE 8000
CMD ["python", "-c", "import os; os.execlp('uvicorn', 'uvicorn', 'api.main:app', '--host', '0.0.0.0', '--port', os.environ.get('PORT', '8000'))"]
