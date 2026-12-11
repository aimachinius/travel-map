FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/root/.cache/huggingface \
    TORCH_HOME=/root/.cache/torch \
    VIETOCR_CACHE=/root/.cache/vietocr

WORKDIR /app/dataset_pipeline

# System dependencies for FFmpeg, OpenCV, and building native wheels if needed
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    build-essential \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
# Install CPU-only PyTorch first (avoids ~5GB of NVIDIA CUDA wheels)
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu && \
    pip install --no-cache-dir -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

# Install Chromium and OS dependencies required by Playwright
RUN playwright install --with-deps chromium

COPY . .

CMD ["sleep", "infinity"]
