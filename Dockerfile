# ─────────────────────────────────────────────────────────────────────────────
#  Voice AI Pipeline Demo — Dockerfile
#  Multi-stage build: keeps final image lean (~600 MB vs ~2 GB naive)
# ─────────────────────────────────────────────────────────────────────────────

# ── Stage 1: build deps ────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# System libs needed by webrtcvad, scipy, soundfile
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    libffi-dev \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt


# ── Stage 2: runtime image ─────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL maintainer="voice-ai-pipeline-demo"
LABEL description="Real-time voice AI pipeline: Whisper STT → GPT-4o → ElevenLabs TTS"

# Runtime system libs
RUN apt-get update && apt-get install -y --no-install-recommends \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /install /usr/local

WORKDIR /app

# Copy application code
COPY backend/   ./backend/
COPY frontend/  ./frontend/

# Non-root user for security
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

# Whisper model cache (volume-mountable)
ENV HF_HOME=/app/.cache
ENV TRANSFORMERS_CACHE=/app/.cache

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')"

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
