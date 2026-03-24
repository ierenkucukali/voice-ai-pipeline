"""Tests for audio utilities."""

import numpy as np
import pytest

from backend.utils.audio import (
    compute_rms,
    frame_generator,
    is_silent,
    pcm16_to_float32,
    resample_audio,
)


def test_pcm16_to_float32_range():
    """Output must be in [-1.0, 1.0]."""
    pcm = np.array([-32768, 0, 32767], dtype=np.int16).tobytes()
    f32 = pcm16_to_float32(pcm)
    assert f32.min() >= -1.0
    assert f32.max() <= 1.0
    assert abs(f32[1]) < 1e-6  # zero maps to zero


def test_pcm16_to_float32_values():
    """Max positive int16 → ~1.0."""
    pcm = np.array([32767], dtype=np.int16).tobytes()
    f32 = pcm16_to_float32(pcm)
    assert abs(f32[0] - 1.0) < 0.001


def test_resample_audio_same_rate():
    """No-op when src_rate == dst_rate."""
    audio = np.random.randn(16_000).astype(np.float32)
    out = resample_audio(audio, 16_000, 16_000)
    np.testing.assert_array_equal(audio, out)


def test_resample_audio_downsample():
    """Downsampling 48k → 16k should produce 1/3 as many samples."""
    audio = np.random.randn(48_000).astype(np.float32)
    out = resample_audio(audio, 48_000, 16_000)
    assert abs(len(out) - 16_000) < 10  # allow small rounding


def test_resample_audio_upsample():
    """Upsampling 8k → 16k should double sample count."""
    audio = np.random.randn(8_000).astype(np.float32)
    out = resample_audio(audio, 8_000, 16_000)
    assert abs(len(out) - 16_000) < 10


def test_frame_generator_exact():
    """Frame generator should yield complete frames only."""
    # 30 ms at 16 kHz = 480 samples = 960 bytes
    frame_bytes = 480 * 2
    total_frames = 5
    pcm = bytes(frame_bytes * total_frames + 100)  # + 100 incomplete bytes
    frames = list(frame_generator(pcm, 30, 16_000))
    assert len(frames) == total_frames
    assert all(len(f) == frame_bytes for f in frames)


def test_compute_rms_silence():
    """All-zero audio → RMS = 0."""
    audio = np.zeros(1000, dtype=np.float32)
    assert compute_rms(audio) == 0.0


def test_is_silent():
    """Silent audio should be detected as silent."""
    silence = np.zeros(1000, dtype=np.float32)
    assert is_silent(silence) is True

    loud = np.ones(1000, dtype=np.float32)
    assert is_silent(loud) is False
