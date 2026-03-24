"""
Whisper STT Engine (backed by faster-whisper / CTranslate2).

Responsibilities
────────────────
  • Load and cache the Whisper model once at startup.
  • Accept raw PCM-16 audio bytes collected by VAD.
  • Resample to 16 kHz mono float32 (Whisper's expected format).
  • Return a TranscriptResult with text + metadata.

Why faster-whisper?
────────────────────
  faster-whisper uses CTranslate2 under the hood, which gives:
    • ~4× speedup over the original OpenAI Whisper on CPU
    • INT8 quantisation → half the memory footprint
    • Same accuracy as the original model
"""

import asyncio
from dataclasses import dataclass
from typing import Optional

import numpy as np
import structlog

from backend.config import Settings
from backend.utils.audio import pcm16_to_float32, resample_audio
from backend.utils.metrics import PipelineMetrics, now

log = structlog.get_logger(__name__)


@dataclass
class TranscriptResult:
    text: str
    language: str
    language_probability: float
    duration_s: float


class WhisperSTT:
    """
    Wrapper around faster-whisper's WhisperModel.

    Usage
    ─────
        stt = WhisperSTT(settings)
        await stt.load()                             # warm up once
        result = await stt.transcribe(pcm_bytes)     # async-friendly
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None
        self._lock = asyncio.Lock()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def load(self) -> None:
        """Load model in a thread pool so startup doesn't block the event loop."""
        async with self._lock:
            if self._model is not None:
                return
            log.info(
                "loading_whisper_model",
                size=self._settings.whisper_model_size,
                device=self._settings.whisper_device,
                compute_type=self._settings.whisper_compute_type,
            )
            self._model = await asyncio.get_event_loop().run_in_executor(
                None, self._load_model
            )
            log.info("whisper_model_ready", size=self._settings.whisper_model_size)

    def _load_model(self):
        from faster_whisper import WhisperModel

        return WhisperModel(
            self._settings.whisper_model_size,
            device=self._settings.whisper_device,
            compute_type=self._settings.whisper_compute_type,
        )

    # ── Transcription ──────────────────────────────────────────────────────

    async def transcribe(
        self,
        pcm_bytes: bytes,
        input_sample_rate: int,
        metrics: Optional[PipelineMetrics] = None,
        language: Optional[str] = None,
    ) -> TranscriptResult:
        """
        Transcribe PCM-16 audio bytes.

        Parameters
        ──────────
        pcm_bytes         : Raw PCM-16 LE bytes from the client.
        input_sample_rate : Sample rate of the incoming audio.
        metrics           : Optional PipelineMetrics to stamp latency.
        language          : BCP-47 language hint (e.g. "en"). None = auto-detect.

        Returns
        ───────
        TranscriptResult with cleaned text and metadata.
        """
        if self._model is None:
            await self.load()

        if metrics:
            metrics.stt_start_at = now()

        # Convert PCM-16 → float32 and resample to 16 kHz
        audio_f32 = pcm16_to_float32(pcm_bytes)
        if input_sample_rate != self._settings.sample_rate:
            audio_f32 = resample_audio(audio_f32, input_sample_rate, self._settings.sample_rate)

        result = await asyncio.get_event_loop().run_in_executor(
            None,
            self._run_transcription,
            audio_f32,
            language,
        )

        if metrics:
            metrics.stt_end_at = now()
            metrics.detected_language = result.language
            metrics.language_probability = result.language_probability

        log.debug(
            "transcription_complete",
            text=result.text[:80],
            language=result.language,
            probability=round(result.language_probability, 3),
            stt_ms=round((metrics.stt_end_at - metrics.stt_start_at) * 1000, 1)
            if metrics and metrics.stt_start_at
            else None,
        )

        return result

    def _run_transcription(
        self,
        audio_f32: np.ndarray,
        language: Optional[str],
    ) -> TranscriptResult:
        """Blocking Whisper inference (run inside executor)."""
        segments, info = self._model.transcribe(
            audio_f32,
            language=language,
            beam_size=5,
            vad_filter=True,         # built-in silero VAD for better accuracy
            vad_parameters={
                "min_silence_duration_ms": 300,
                "speech_pad_ms": 200,
            },
        )

        # Collect all segments (generator → list)
        text_parts = [seg.text for seg in segments]
        full_text = " ".join(text_parts).strip()

        return TranscriptResult(
            text=full_text,
            language=info.language,
            language_probability=info.language_probability,
            duration_s=info.duration,
        )
