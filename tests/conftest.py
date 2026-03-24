"""Shared test fixtures."""

import numpy as np
import pytest

from backend.config import Settings


@pytest.fixture
def mock_settings(monkeypatch) -> Settings:
    """Return a Settings instance with dummy API keys for unit tests."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-000000000000")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-000000000000")
    monkeypatch.setenv("WHISPER_MODEL_SIZE", "tiny")
    monkeypatch.setenv("WHISPER_DEVICE", "cpu")
    return Settings()  # type: ignore[call-arg]


@pytest.fixture
def silence_pcm() -> bytes:
    """3 seconds of silence at 16 kHz PCM-16."""
    samples = np.zeros(16_000 * 3, dtype=np.int16)
    return samples.tobytes()


@pytest.fixture
def speech_pcm() -> bytes:
    """3 seconds of synthetic speech-like audio at 16 kHz PCM-16."""
    sr = 16_000
    t = np.linspace(0, 3.0, sr * 3, endpoint=False)
    audio = (
        0.4 * np.sin(2 * np.pi * 150 * t)
        + 0.3 * np.sin(2 * np.pi * 300 * t)
        + 0.1 * np.random.randn(len(t))
    )
    audio = np.clip(audio, -1.0, 1.0)
    return (audio * 32767).astype(np.int16).tobytes()
