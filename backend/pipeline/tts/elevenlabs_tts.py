"""
ElevenLabs TTS Engine — WebSocket Streaming Mode.

Architecture
────────────
  ElevenLabs exposes a WebSocket endpoint that accepts text incrementally
  and returns synthesised audio in real-time as the model generates it.
  This is fundamentally different from the REST /stream endpoint which
  requires a complete sentence before it starts generating.

  WebSocket flow:
    1. Connect with voice_id + model_id in query params.
    2. Send BOS (beginning-of-stream) JSON with voice_settings.
    3. Stream text chunks as they arrive from the LLM.
    4. Receive MP3 audio chunks — start playing immediately.
    5. Send EOS (empty text) when LLM is done.
    6. Receive final audio, close connection.

  Key latency win: ElevenLabs can start synthesising before the LLM
  has finished generating — they run in parallel. This shaves ~300-500 ms
  off E2E latency compared to a sequential approach.

Sentence buffering
──────────────────
  ElevenLabs performs better when given complete sentences vs fragments.
  SentenceBuffer batches LLM tokens into sentence-boundary-aware chunks:

    min_chars=20   — don't flush tiny fragments
    max_chars=200  — flush even without a boundary to keep latency low
"""

import asyncio
import base64
import json
import re
from typing import AsyncIterator, Optional

import structlog
import websockets
from websockets.exceptions import ConnectionClosed

from backend.config import Settings
from backend.utils.metrics import PipelineMetrics, now

log = structlog.get_logger(__name__)

ELEVENLABS_WS_URL = (
    "wss://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream-input"
    "?model_id={model_id}&output_format=mp3_44100_128&optimize_streaming_latency=4"
)


class SentenceBuffer:
    """
    Intelligent text chunker for streaming TTS.

    Accumulates LLM tokens and yields them in sentence-boundary-aware
    chunks to maximise TTS prosody quality while minimising latency.
    """

    BOUNDARIES = re.compile(r"[.!?;]\s+")
    MIN_CHARS = 20
    MAX_CHARS = 200

    def __init__(self) -> None:
        self._buf = ""

    def push(self, token: str) -> Optional[str]:
        """
        Add a token and return a text chunk if it's time to synthesise.
        Returns None if more tokens are needed.
        """
        self._buf += token
        if len(self._buf) < self.MIN_CHARS:
            return None

        # Prefer natural sentence boundaries
        match = re.search(r"[.!?;]\s+", self._buf)
        if match:
            chunk = self._buf[: match.end()]
            self._buf = self._buf[match.end() :]
            return chunk

        # Force flush on long buffers to cap latency
        if len(self._buf) >= self.MAX_CHARS:
            # Try to break at whitespace
            space_idx = self._buf.rfind(" ", self.MIN_CHARS, self.MAX_CHARS)
            cut = space_idx + 1 if space_idx != -1 else self.MAX_CHARS
            chunk = self._buf[:cut]
            self._buf = self._buf[cut:]
            return chunk

        return None

    def flush(self) -> Optional[str]:
        """Flush any remaining buffer content (call after LLM finishes)."""
        if self._buf.strip():
            chunk = self._buf.strip()
            self._buf = ""
            return chunk
        return None


class ElevenLabsTTS:
    """
    ElevenLabs TTS engine using the WebSocket streaming input API.

    Accepts an async iterator of text tokens (from the LLM) and
    yields MP3 audio bytes as they arrive from ElevenLabs.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def synthesize_stream(
        self,
        token_stream: AsyncIterator[str],
        metrics: Optional[PipelineMetrics] = None,
        voice_id: Optional[str] = None,
    ) -> AsyncIterator[bytes]:
        """
        Core streaming synthesis method.

        Connects to ElevenLabs via WebSocket, pipes token_stream in,
        and yields raw MP3 bytes as the model generates audio.

        The first audio byte arrival is stamped into metrics.tts_first_byte_at,
        which is used to compute TTFB and E2E latency.
        """
        _voice_id = voice_id or self._settings.elevenlabs_voice_id
        url = ELEVENLABS_WS_URL.format(
            voice_id=_voice_id,
            model_id=self._settings.elevenlabs_model_id,
        )

        audio_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue()
        first_byte_received = False

        async def _send_text(ws) -> None:
            """Coroutine: read LLM tokens → send to ElevenLabs."""
            buf = SentenceBuffer()

            try:
                # BOS — voice settings + API key
                await ws.send(
                    json.dumps(
                        {
                            "text": " ",
                            "voice_settings": {
                                "stability": 0.5,
                                "similarity_boost": 0.75,
                                "style": 0.0,
                                "use_speaker_boost": True,
                            },
                            "generation_config": {
                                "chunk_length_schedule": [120, 160, 250, 290],
                            },
                            "xi_api_key": self._settings.elevenlabs_api_key,
                        }
                    )
                )

                # Stream tokens
                async for token in token_stream:
                    chunk = buf.push(token)
                    if chunk:
                        await ws.send(json.dumps({"text": chunk}))

                # Flush remainder
                remaining = buf.flush()
                if remaining:
                    await ws.send(json.dumps({"text": remaining}))

                # EOS
                await ws.send(json.dumps({"text": ""}))

            except Exception as exc:
                log.error("tts_send_error", error=str(exc))
                await audio_queue.put(None)

        async def _recv_audio(ws) -> None:
            """Coroutine: receive ElevenLabs responses → put audio into queue."""
            nonlocal first_byte_received
            try:
                async for message in ws:
                    data = json.loads(message)
                    if data.get("audio"):
                        audio_bytes = base64.b64decode(data["audio"])
                        if not first_byte_received:
                            if metrics:
                                metrics.tts_first_byte_at = now()
                            first_byte_received = True
                            log.debug(
                                "tts_first_byte",
                                ttfb_ms=round(metrics.tts_ttfb_ms or 0, 1)
                                if metrics
                                else None,
                            )
                        if metrics:
                            metrics.audio_bytes_out += len(audio_bytes)
                        await audio_queue.put(audio_bytes)
                    elif data.get("isFinal"):
                        break
            except ConnectionClosed:
                pass
            except Exception as exc:
                log.error("tts_recv_error", error=str(exc))
            finally:
                await audio_queue.put(None)  # sentinel

        if metrics:
            metrics.tts_start_at = now()

        try:
            async with websockets.connect(
                url,
                additional_headers={"xi-api-key": self._settings.elevenlabs_api_key},
                ping_interval=20,
                ping_timeout=10,
            ) as ws:
                # Run send and receive concurrently
                recv_task = asyncio.create_task(_recv_audio(ws))
                send_task = asyncio.create_task(_send_text(ws))

                # Yield audio chunks as they arrive
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        break
                    yield chunk

                await asyncio.gather(send_task, recv_task, return_exceptions=True)

        except Exception as exc:
            log.error("tts_connection_error", error=str(exc))
            raise

        finally:
            if metrics:
                metrics.tts_end_at = now()
