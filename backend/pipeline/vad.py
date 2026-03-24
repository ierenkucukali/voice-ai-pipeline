"""
Voice Activity Detection (VAD) using Google's WebRTC VAD.

Responsibilities
────────────────
  • Accept a continuous stream of raw PCM-16 audio frames.
  • Detect speech start / speech end events.
  • Buffer speech audio for Whisper (only speech, no silence).
  • Emit events the orchestrator acts on.

Why WebRTC VAD?
───────────────
  • Extremely fast (< 1 ms per frame in C)
  • Battle-tested in billions of WebRTC calls
  • No ML model download required
  • Works offline
  • Four aggressiveness levels for different noise environments
"""

import collections
from dataclasses import dataclass, field
from enum import auto, Enum
from typing import Iterator, Optional

import webrtcvad

from backend.config import Settings
from backend.utils.audio import frame_generator


class VADEvent(Enum):
    SPEECH_START = auto()
    SPEECH_END = auto()
    AUDIO_FRAME = auto()


@dataclass
class VADResult:
    event: VADEvent
    audio_buffer: bytes = b""   # populated on SPEECH_END: full utterance PCM


class VoiceActivityDetector:
    """
    Ring-buffer based VAD that emits clean speech segments.

    Algorithm
    ─────────
      1. Maintain a ring buffer of the last N frames (padding before speech).
      2. Once speech detected, accumulate frames into voiced_frames.
      3. After silence_frames consecutive silent frames → declare end-of-speech.
      4. Emit SPEECH_END with the full buffered PCM.

    This gives clean audio boundaries without clipping word beginnings.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._vad = webrtcvad.Vad(settings.vad_aggressiveness)
        self._sample_rate = settings.sample_rate
        self._frame_duration_ms = settings.vad_frame_duration_ms
        self._silence_frames_threshold = settings.silence_frames

        # Ring buffer for pre-roll (capture audio just before speech starts)
        num_padding_frames = 10  # ~300 ms of context before speech onset
        self._ring_buffer: collections.deque = collections.deque(
            maxlen=num_padding_frames
        )

        self._in_speech = False
        self._voiced_frames: list[bytes] = []
        self._num_silent = 0

    def process(self, pcm_bytes: bytes) -> Iterator[VADResult]:
        """
        Process incoming PCM-16 bytes and yield VAD events.

        pcm_bytes may contain multiple frames; they are split automatically.
        """
        for frame in frame_generator(
            pcm_bytes,
            self._frame_duration_ms,
            self._sample_rate,
        ):
            yield from self._process_frame(frame)

    def _process_frame(self, frame: bytes) -> Iterator[VADResult]:
        is_speech = self._vad.is_speech(frame, self._sample_rate)

        if not self._in_speech:
            self._ring_buffer.append((frame, is_speech))
            num_voiced = sum(1 for _, s in self._ring_buffer if s)
            # Trigger speech start when >90% of ring buffer is voiced
            if num_voiced > 0.9 * self._ring_buffer.maxlen:
                self._in_speech = True
                self._voiced_frames = [f for f, _ in self._ring_buffer]
                self._ring_buffer.clear()
                self._num_silent = 0
                yield VADResult(event=VADEvent.SPEECH_START)
        else:
            self._voiced_frames.append(frame)
            yield VADResult(event=VADEvent.AUDIO_FRAME, audio_buffer=frame)

            if is_speech:
                self._num_silent = 0
            else:
                self._num_silent += 1
                if self._num_silent > self._silence_frames_threshold:
                    # End of utterance
                    self._in_speech = False
                    utterance = b"".join(self._voiced_frames)
                    self._voiced_frames = []
                    self._ring_buffer.clear()
                    self._num_silent = 0
                    yield VADResult(event=VADEvent.SPEECH_END, audio_buffer=utterance)

    def reset(self) -> None:
        """Reset internal state (call between sessions)."""
        self._in_speech = False
        self._voiced_frames = []
        self._ring_buffer.clear()
        self._num_silent = 0

    @property
    def in_speech(self) -> bool:
        return self._in_speech
