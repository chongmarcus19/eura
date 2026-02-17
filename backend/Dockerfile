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

# Install CPU-only PyTorch first (saves ~1.5GB vs CUDA version)
RUN pip install --no-cache-dir \
    torch torchvision \
    --index-url https://download.pytorch.org/whl/cpu

# Copy and install requirements
COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy the backend code
COPY . .
# Railway sets PORT dynamically
EXPOSE 8000
CMD ["python", "-c", "import os; os.execlp('uvicorn', 'uvicorn', 'api.main:app', '--host', '0.0.0.0', '--port', os.environ.get('PORT', '8000'))"]
