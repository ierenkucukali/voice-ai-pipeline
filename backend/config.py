"""
Configuration management via pydantic-settings.
All values sourced from environment / .env file.
"""

from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── OpenAI ────────────────────────────────────────────────────────────
    openai_api_key: Optional[str] = Field(None, description="OpenAI API key")
    openai_model: str = Field("gpt-4o", description="Chat completion model")
    openai_base_url: Optional[str] = Field(None, description="Custom base URL (e.g. Azure OpenAI)")

    # ── ElevenLabs ────────────────────────────────────────────────────────
    elevenlabs_api_key: Optional[str] = Field(None, description="ElevenLabs API key")
    elevenlabs_voice_id: str = Field(
        "21m00Tcm4TlvDq8ikWAM",
        description="ElevenLabs voice ID (default: Rachel)",
    )
    elevenlabs_model_id: str = Field(
        "eleven_turbo_v2_5",
        description="ElevenLabs model (turbo = lowest latency)",
    )

    # ── Whisper (faster-whisper) ───────────────────────────────────────────
    whisper_model_size: str = Field(
        "base",
        description="Whisper model size: tiny | base | small | medium | large-v3",
    )
    whisper_device: str = Field("cpu", description="cpu | cuda")
    whisper_compute_type: str = Field(
        "int8",
        description="int8 (fastest on CPU) | float16 | float32",
    )

    # ── Server ────────────────────────────────────────────────────────────
    host: str = Field("0.0.0.0", description="Bind host")
    port: int = Field(8000, description="Bind port")
    log_level: str = Field("info", description="Logging level")
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])

    # ── Audio ─────────────────────────────────────────────────────────────
    sample_rate: int = Field(16_000, description="Target sample rate for Whisper (Hz)")
    chunk_duration_ms: int = Field(100, description="Client audio chunk size (ms)")

    # ── VAD ───────────────────────────────────────────────────────────────
    vad_aggressiveness: int = Field(
        2,
        description="WebRTC VAD aggressiveness 0-3 (0=least, 3=most)",
    )
    vad_frame_duration_ms: int = Field(
        30,
        description="VAD frame size: 10 | 20 | 30 ms",
    )
    silence_threshold_ms: int = Field(
        700,
        description="Consecutive silence ms before triggering STT",
    )

    # ── LLM Generation ────────────────────────────────────────────────────
    system_prompt: str = Field(
        default=(
            "You are a helpful, conversational voice assistant. "
            "Keep responses concise and natural — 1-3 sentences unless detail is requested. "
            "Avoid markdown, bullet points, or any formatting that does not translate well to speech."
        )
    )
    max_tokens: int = Field(500, description="Max LLM response tokens")
    temperature: float = Field(0.7, description="LLM sampling temperature")

    # ── Derived ───────────────────────────────────────────────────────────
    @property
    def vad_frame_samples(self) -> int:
        """Samples per VAD frame at the configured sample rate."""
        return int(self.sample_rate * self.vad_frame_duration_ms / 1000)

    @property
    def silence_frames(self) -> int:
        """Number of silent VAD frames required to trigger end-of-utterance."""
        return self.silence_threshold_ms // self.vad_frame_duration_ms

    @field_validator("vad_aggressiveness")
    @classmethod
    def validate_vad_aggressiveness(cls, v: int) -> int:
        if v not in (0, 1, 2, 3):
            raise ValueError("vad_aggressiveness must be 0, 1, 2, or 3")
        return v

    @field_validator("vad_frame_duration_ms")
    @classmethod
    def validate_frame_duration(cls, v: int) -> int:
        if v not in (10, 20, 30):
            raise ValueError("vad_frame_duration_ms must be 10, 20, or 30")
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings (singleton)."""
    return Settings()  # type: ignore[call-arg]
