"""
Latency metrics tracker.

Tracks high-resolution timestamps at each pipeline stage and computes
the key latency numbers that matter for real-time voice AI:

  stt_ms      — Whisper transcription time (speech end → transcript ready)
  llm_ttft_ms — LLM time-to-first-token
  tts_ttfb_ms — TTS time-to-first-audio-byte (from first sentence sent)
  e2e_ms      — Full end-to-end: speech silence detected → first audio byte
"""

import time
from dataclasses import dataclass, field
from typing import Optional

import structlog

log = structlog.get_logger(__name__)


@dataclass
class PipelineMetrics:
    """Mutable metrics bag threaded through a single pipeline run."""

    # Raw monotonic timestamps (seconds)
    speech_end_at: Optional[float] = None
    stt_start_at: Optional[float] = None
    stt_end_at: Optional[float] = None
    llm_start_at: Optional[float] = None
    llm_first_token_at: Optional[float] = None
    llm_end_at: Optional[float] = None
    tts_start_at: Optional[float] = None
    tts_first_byte_at: Optional[float] = None
    tts_end_at: Optional[float] = None

    # Counters
    total_tokens: int = 0
    audio_bytes_out: int = 0

    # Whisper metadata
    detected_language: Optional[str] = None
    language_probability: Optional[float] = None

    # ── Computed latencies (ms) ────────────────────────────────────────────

    @property
    def stt_ms(self) -> Optional[float]:
        if self.stt_start_at and self.stt_end_at:
            return (self.stt_end_at - self.stt_start_at) * 1000
        return None

    @property
    def llm_ttft_ms(self) -> Optional[float]:
        """Time from LLM request to first streamed token."""
        if self.llm_start_at and self.llm_first_token_at:
            return (self.llm_first_token_at - self.llm_start_at) * 1000
        return None

    @property
    def llm_total_ms(self) -> Optional[float]:
        if self.llm_start_at and self.llm_end_at:
            return (self.llm_end_at - self.llm_start_at) * 1000
        return None

    @property
    def tts_ttfb_ms(self) -> Optional[float]:
        """Time from first sentence sent to ElevenLabs → first audio byte."""
        if self.tts_start_at and self.tts_first_byte_at:
            return (self.tts_first_byte_at - self.tts_start_at) * 1000
        return None

    @property
    def e2e_ms(self) -> Optional[float]:
        """Total latency: speech silence detected → first audio byte played."""
        if self.speech_end_at and self.tts_first_byte_at:
            return (self.tts_first_byte_at - self.speech_end_at) * 1000
        return None

    def to_dict(self) -> dict:
        return {
            "stt_ms": round(self.stt_ms, 1) if self.stt_ms else None,
            "llm_ttft_ms": round(self.llm_ttft_ms, 1) if self.llm_ttft_ms else None,
            "llm_total_ms": round(self.llm_total_ms, 1) if self.llm_total_ms else None,
            "tts_ttfb_ms": round(self.tts_ttfb_ms, 1) if self.tts_ttfb_ms else None,
            "e2e_ms": round(self.e2e_ms, 1) if self.e2e_ms else None,
            "total_tokens": self.total_tokens,
            "audio_bytes_out": self.audio_bytes_out,
            "detected_language": self.detected_language,
        }

    def log_summary(self, session_id: str) -> None:
        log.info(
            "pipeline_metrics",
            session_id=session_id,
            **{k: v for k, v in self.to_dict().items() if v is not None},
        )


def now() -> float:
    """High-resolution monotonic timestamp."""
    return time.monotonic()
