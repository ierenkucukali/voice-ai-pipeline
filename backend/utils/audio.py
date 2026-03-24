"""
Audio utilities: resampling, PCM conversion, VAD framing.
"""

import struct
from typing import Iterator

import numpy as np
from scipy.signal import resample_poly


def pcm16_to_float32(pcm_bytes: bytes) -> np.ndarray:
    """Convert raw PCM-16 LE bytes → float32 numpy array in [-1.0, 1.0]."""
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    return samples.astype(np.float32) / 32768.0


def float32_to_pcm16(audio: np.ndarray) -> bytes:
    """Convert float32 numpy array → PCM-16 LE bytes."""
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767).astype(np.int16).tobytes()


def resample_audio(
    audio: np.ndarray,
    src_rate: int,
    dst_rate: int,
) -> np.ndarray:
    """High-quality polyphase resampling using scipy."""
    if src_rate == dst_rate:
        return audio
    from math import gcd
    g = gcd(dst_rate, src_rate)
    up = dst_rate // g
    down = src_rate // g
    return resample_poly(audio, up, down).astype(np.float32)


def frame_generator(
    pcm_bytes: bytes,
    frame_duration_ms: int,
    sample_rate: int,
) -> Iterator[bytes]:
    """
    Yield fixed-size PCM-16 frames from a byte buffer.

    VAD requires exact frame sizes: 10 / 20 / 30 ms of PCM-16 audio.
    Any trailing bytes that don't fill a complete frame are discarded.
    """
    frame_bytes = int(sample_rate * frame_duration_ms / 1000) * 2  # 2 bytes per sample (int16)
    offset = 0
    while offset + frame_bytes <= len(pcm_bytes):
        yield pcm_bytes[offset : offset + frame_bytes]
        offset += frame_bytes


def compute_rms(audio: np.ndarray) -> float:
    """Root-mean-square energy of an audio array."""
    return float(np.sqrt(np.mean(np.square(audio))))


def is_silent(audio: np.ndarray, threshold: float = 0.01) -> bool:
    """Simple energy-based silence check (fallback when VAD unavailable)."""
    return compute_rms(audio) < threshold
