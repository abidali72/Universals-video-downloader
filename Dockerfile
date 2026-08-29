# ============================================================================
# Universal Video Downloader - multi-stage Dockerfile
# Base: python:3.10-slim
# ============================================================================

# --- Stage 1: build wheel for faster installs -------------------------------
FROM python:3.10-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /wheels

# Install build deps and FFmpeg for wheel builds.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc \
    g++ \
    libxml2-dev \
    libxslt1-dev \
    zlib1g-dev \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Python build-time deps as wheels.
RUN pip wheel --wheel-dir=/wheels \
    yt-dlp \
    requests \
    PyYAML \
    tqdm \
    mutagen \
    fastapi \
    "uvicorn[standard]" \
    pydantic \
    python-multipart \
    redis \
    rq \
    instaloader \
    beautifulsoup4 \
    lxml \
    selenium \
    webdriver-manager

# --- Stage 2: runtime -------------------------------------------------------
FROM python:3.10-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Runtime system deps: FFmpeg (merging/audio), ca-certificates, fonts for
# Selenium headless Chrome, and curl for healthchecks.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    curl \
    fonts-liberation \
    unzip \
    xvfb \
    libnss3 \
    libnspr4 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libasound2 \
    && rm -rf /var/lib/apt/lists/*

# Copy wheels and install (no source build needed at runtime).
COPY --from=builder /wheels /wheels
RUN pip install --no-index --find-links=/wheels \
    yt-dlp requests PyYAML tqdm mutagen \
    fastapi "uvicorn[standard]" pydantic python-multipart \
    redis rq instaloader beautifulsoup4 lxml selenium webdriver-manager

# Project files.
COPY . /app

# Non-root user for safety.
RUN useradd --create-home --shell /bin/bash downloader \
    && mkdir -p /app/downloads /app/cookies \
    && chown -R downloader:downloader /app
USER downloader

# Keep Python importable.
ENV PYTHONPATH=/app

# Healthcheck hits the API health endpoint.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

# Default: run the REST API.
EXPOSE 8000
CMD ["python", "-m", "src.api.server"]

