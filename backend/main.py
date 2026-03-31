"""
FastAPI application entry point.

Startup sequence
────────────────
  1. Load settings from .env
  2. Configure structured logging
  3. Pre-warm pipeline components (Whisper model load)
  4. Mount WebSocket and REST routes
  5. Serve frontend static files

The lifespan context manager ensures clean startup/shutdown:
  - Model warm-up before accepting traffic
  - No dangling threads on shutdown
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router as api_router
from backend.api.websocket_handler import VoiceWebSocketHandler
from backend.config import get_settings
from backend.pipeline.orchestrator import PipelineOrchestrator

# ── Structured logging setup ──────────────────────────────────────────────────

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.dev.ConsoleRenderer() if True else structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
)

log = structlog.get_logger(__name__)
settings = get_settings()

# ── Global pipeline orchestrator (shared across connections) ───────────────────

orchestrator = PipelineOrchestrator(settings)
ws_handler = VoiceWebSocketHandler(orchestrator)


# ── Application lifespan ──────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Pre-warm pipeline on startup; clean up on shutdown."""
    log.info(
        "startup",
        whisper=settings.whisper_model_size,
        llm=settings.openai_model,
        tts=settings.elevenlabs_model_id,
    )
    if settings.openai_api_key and settings.elevenlabs_api_key:
        await orchestrator.startup()
    else:
        log.warning(
            "api_keys_missing",
            message="OPENAI_API_KEY or ELEVENLABS_API_KEY not set — pipeline disabled. "
                    "Set them in .env and restart.",
        )
    log.info("server_ready", host=settings.host, port=settings.port)
    yield
    log.info("shutdown")


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(
    title="Voice AI Pipeline Demo",
    description=(
        "Real-time voice AI pipeline: Whisper STT → GPT-4o LLM → ElevenLabs TTS "
        "with end-to-end streaming inference and latency benchmarks."
    ),
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS — allow browser clients from any origin in development
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routes ────────────────────────────────────────────────────────────────────

app.include_router(api_router, prefix="/api/v1")


@app.websocket("/ws/voice")
async def voice_endpoint(websocket: WebSocket):
    """
    WebSocket voice endpoint.

    Binary frames  → PCM-16 LE audio @ 16 kHz mono
    Text frames    → JSON control messages
    """
    await ws_handler.handle(websocket)


# ── Static file serving (frontend) ────────────────────────────────────────────

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/", response_class=FileResponse)
    async def serve_frontend():
        """Serve the voice AI demo frontend."""
        return FileResponse(str(FRONTEND_DIR / "index.html"))
else:
    @app.get("/")
    async def root():
        return {
            "message": "Voice AI Pipeline Demo API",
            "docs": "/docs",
            "websocket": "ws://localhost:8000/ws/voice",
            "health": "/api/v1/health",
        }


# ── Dev entrypoint ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level=settings.log_level,
    )
