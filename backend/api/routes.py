"""
REST API routes — health check, session info, and static file serving.
"""

import platform
import sys
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from backend.config import Settings, get_settings
from backend.pipeline.orchestrator import PipelineOrchestrator

router = APIRouter()
_startup_time = time.time()


@router.get("/health", tags=["system"])
async def health_check(settings: Settings = Depends(get_settings)):
    """Liveness probe — returns 200 when the server is ready."""
    return {
        "status": "ok",
        "uptime_s": round(time.time() - _startup_time, 1),
        "whisper_model": settings.whisper_model_size,
        "llm_model": settings.openai_model,
        "tts_model": settings.elevenlabs_model_id,
        "python": sys.version.split()[0],
        "platform": platform.system(),
    }


@router.get("/pipeline/info", tags=["pipeline"])
async def pipeline_info(settings: Settings = Depends(get_settings)):
    """Return current pipeline configuration."""
    return {
        "stt": {
            "engine": "faster-whisper",
            "model": settings.whisper_model_size,
            "device": settings.whisper_device,
            "compute_type": settings.whisper_compute_type,
        },
        "llm": {
            "engine": "openai",
            "model": settings.openai_model,
            "max_tokens": settings.max_tokens,
            "temperature": settings.temperature,
            "streaming": True,
        },
        "tts": {
            "engine": "elevenlabs",
            "model": settings.elevenlabs_model_id,
            "voice_id": settings.elevenlabs_voice_id,
            "streaming": True,
            "protocol": "websocket",
        },
        "vad": {
            "engine": "webrtcvad",
            "aggressiveness": settings.vad_aggressiveness,
            "frame_duration_ms": settings.vad_frame_duration_ms,
            "silence_threshold_ms": settings.silence_threshold_ms,
        },
        "audio": {
            "sample_rate": settings.sample_rate,
            "format": "pcm16",
        },
    }
