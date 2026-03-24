"""
Pipeline Orchestrator — the central coordinator of the voice AI pipeline.

This is where the magic happens. The orchestrator:
  1. Accepts raw audio bytes from the WebSocket handler.
  2. Runs VAD to detect speech boundaries.
  3. On speech end: runs Whisper STT.
  4. Feeds transcript to the LLM (streaming).
  5. Feeds LLM token stream to ElevenLabs TTS (streaming).
  6. Yields events back to the WebSocket handler for client delivery.

Streaming parallelism
─────────────────────
  The critical latency optimisation is that LLM and TTS run in parallel:

  Timeline (sequential):
    [STT 400ms] → [LLM 800ms total] → [TTS 400ms]  = ~1600ms

  Timeline (streaming pipeline):
    [STT 400ms] → [LLM: first token 300ms] → [TTS starts] → [first audio ~700ms]
                  [LLM continues...]          [TTS continues...]

  Result: ~900ms E2E vs ~1600ms sequential — nearly 2× faster.

Event protocol
──────────────
  The orchestrator is event-driven. It yields PipelineEvent objects that
  the WebSocket handler translates into JSON/binary messages for the client.
"""

import asyncio
import base64
from dataclasses import dataclass, field
from enum import auto, Enum
from typing import AsyncIterator, Callable, Optional

import structlog

from backend.config import Settings
from backend.pipeline.llm.openai_llm import ConversationHistory, OpenAILLM
from backend.pipeline.stt.whisper_stt import WhisperSTT
from backend.pipeline.tts.elevenlabs_tts import ElevenLabsTTS
from backend.pipeline.vad import VADEvent, VoiceActivityDetector
from backend.utils.metrics import PipelineMetrics, now

log = structlog.get_logger(__name__)


# ─── Pipeline events ──────────────────────────────────────────────────────────


class EventType(Enum):
    SPEECH_STARTED = auto()
    SPEECH_ENDED = auto()
    TRANSCRIPT_PARTIAL = auto()
    TRANSCRIPT_FINAL = auto()
    LLM_TOKEN = auto()
    LLM_COMPLETE = auto()
    TTS_STARTED = auto()
    AUDIO_CHUNK = auto()         # base64-encoded MP3 bytes
    AUDIO_COMPLETE = auto()
    METRICS = auto()
    ERROR = auto()


@dataclass
class PipelineEvent:
    type: EventType
    data: dict = field(default_factory=dict)


# ─── Session state ────────────────────────────────────────────────────────────


class PipelineSession:
    """Per-connection state: history, config overrides, active tasks."""

    def __init__(
        self,
        session_id: str,
        settings: Settings,
        voice_id: Optional[str] = None,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        language: Optional[str] = None,
    ) -> None:
        self.session_id = session_id
        self.settings = settings
        self.voice_id = voice_id or settings.elevenlabs_voice_id
        self.model = model or settings.openai_model
        self.system_prompt = system_prompt or settings.system_prompt
        self.language = language
        self.history = ConversationHistory()


# ─── Orchestrator ─────────────────────────────────────────────────────────────


class PipelineOrchestrator:
    """
    Manages all pipeline components and wires them together.

    One instance is shared across all sessions. Components are
    initialised once and reused — model loading is expensive.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._stt = WhisperSTT(settings)
        self._llm = OpenAILLM(settings)
        self._tts = ElevenLabsTTS(settings)

    async def startup(self) -> None:
        """Pre-warm all components (call from FastAPI lifespan)."""
        await self._stt.load()
        self._llm.build_client()
        log.info("pipeline_ready")

    def create_session(
        self,
        session_id: str,
        voice_id: Optional[str] = None,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        language: Optional[str] = None,
    ) -> PipelineSession:
        return PipelineSession(
            session_id=session_id,
            settings=self._settings,
            voice_id=voice_id,
            model=model,
            system_prompt=system_prompt,
            language=language,
        )

    # ── Audio ingestion ────────────────────────────────────────────────────

    async def handle_audio_stream(
        self,
        session: PipelineSession,
        audio_iter: AsyncIterator[bytes],
        input_sample_rate: int = 16_000,
    ) -> AsyncIterator[PipelineEvent]:
        """
        Main entry point: consume raw audio bytes, yield pipeline events.

        audio_iter streams PCM-16 LE bytes at input_sample_rate.
        This method runs the VAD → STT → LLM → TTS pipeline automatically.

        Yields PipelineEvent for every meaningful state change.
        """
        vad = VoiceActivityDetector(self._settings)
        event_queue: asyncio.Queue[Optional[PipelineEvent]] = asyncio.Queue()

        async def _process() -> None:
            try:
                async for pcm_chunk in audio_iter:
                    for vad_result in vad.process(pcm_chunk):
                        if vad_result.event == VADEvent.SPEECH_START:
                            await event_queue.put(
                                PipelineEvent(type=EventType.SPEECH_STARTED)
                            )

                        elif vad_result.event == VADEvent.SPEECH_END:
                            await event_queue.put(
                                PipelineEvent(type=EventType.SPEECH_ENDED)
                            )
                            # Run STT → LLM → TTS pipeline on the utterance
                            await self._run_inference(
                                session=session,
                                utterance_pcm=vad_result.audio_buffer,
                                input_sample_rate=input_sample_rate,
                                event_queue=event_queue,
                            )
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                log.error("audio_stream_error", session_id=session.session_id, error=str(exc))
                await event_queue.put(
                    PipelineEvent(
                        type=EventType.ERROR,
                        data={"code": "stream_error", "message": str(exc)},
                    )
                )
            finally:
                await event_queue.put(None)  # sentinel

        process_task = asyncio.create_task(_process())

        try:
            while True:
                event = await event_queue.get()
                if event is None:
                    break
                yield event
        finally:
            process_task.cancel()
            await asyncio.gather(process_task, return_exceptions=True)

    async def run_single_utterance(
        self,
        session: PipelineSession,
        utterance_pcm: bytes,
        input_sample_rate: int = 16_000,
    ) -> AsyncIterator[PipelineEvent]:
        """
        Process a single committed utterance (client sends audio.commit).
        Used when VAD is disabled or client controls utterance boundaries.
        """
        event_queue: asyncio.Queue[Optional[PipelineEvent]] = asyncio.Queue()

        async def _run() -> None:
            try:
                await self._run_inference(
                    session=session,
                    utterance_pcm=utterance_pcm,
                    input_sample_rate=input_sample_rate,
                    event_queue=event_queue,
                )
            finally:
                await event_queue.put(None)

        task = asyncio.create_task(_run())
        try:
            while True:
                event = await event_queue.get()
                if event is None:
                    break
                yield event
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    # ── Core inference pipeline ────────────────────────────────────────────

    async def _run_inference(
        self,
        session: PipelineSession,
        utterance_pcm: bytes,
        input_sample_rate: int,
        event_queue: asyncio.Queue,
    ) -> None:
        """
        STT → LLM → TTS pipeline for a single utterance.

        Runs inside the audio-processing task. Puts events into event_queue
        which is consumed by handle_audio_stream and yielded to the caller.
        """
        metrics = PipelineMetrics(speech_end_at=now())

        # ── 1. STT ─────────────────────────────────────────────────────────
        try:
            transcript = await self._stt.transcribe(
                utterance_pcm,
                input_sample_rate=input_sample_rate,
                metrics=metrics,
                language=session.language,
            )
        except Exception as exc:
            log.error("stt_error", session_id=session.session_id, error=str(exc))
            await event_queue.put(
                PipelineEvent(
                    type=EventType.ERROR,
                    data={"code": "stt_failed", "message": str(exc)},
                )
            )
            return

        if not transcript.text.strip():
            log.debug("empty_transcript", session_id=session.session_id)
            return

        await event_queue.put(
            PipelineEvent(
                type=EventType.TRANSCRIPT_FINAL,
                data={
                    "text": transcript.text,
                    "language": transcript.language,
                    "confidence": round(transcript.language_probability, 3),
                    "stt_ms": round(metrics.stt_ms or 0, 1),
                },
            )
        )

        # Update history
        session.history.add_user(transcript.text)

        # ── 2. LLM (streaming) + 3. TTS (streaming) ───────────────────────
        # The LLM token stream is consumed by both:
        #   a) event_queue (for client token delivery)
        #   b) TTS engine (for audio synthesis)
        # We fan out with a queue-based multiplexer.

        llm_full_text: list[str] = []
        tts_input_queue: asyncio.Queue[Optional[str]] = asyncio.Queue(maxsize=100)

        async def _llm_to_tts() -> None:
            """Fan LLM tokens → client events + TTS input queue."""
            try:
                async for token in self._llm.generate_stream(
                    user_text=transcript.text,
                    history=session.history.to_list()[:-1],  # exclude latest user turn
                    metrics=metrics,
                    system_prompt=session.system_prompt,
                ):
                    llm_full_text.append(token)
                    await event_queue.put(
                        PipelineEvent(type=EventType.LLM_TOKEN, data={"token": token})
                    )
                    await tts_input_queue.put(token)
            except Exception as exc:
                log.error("llm_error", session_id=session.session_id, error=str(exc))
                await event_queue.put(
                    PipelineEvent(
                        type=EventType.ERROR,
                        data={"code": "llm_failed", "message": str(exc)},
                    )
                )
            finally:
                await tts_input_queue.put(None)  # signal TTS that LLM is done

        async def _tts_from_queue() -> None:
            """Consume TTS input queue → yield audio events."""
            await event_queue.put(PipelineEvent(type=EventType.TTS_STARTED))

            async def _token_gen() -> AsyncIterator[str]:
                while True:
                    token = await tts_input_queue.get()
                    if token is None:
                        return
                    yield token

            try:
                async for audio_chunk in self._tts.synthesize_stream(
                    token_stream=_token_gen(),
                    metrics=metrics,
                    voice_id=session.voice_id,
                ):
                    encoded = base64.b64encode(audio_chunk).decode("ascii")
                    await event_queue.put(
                        PipelineEvent(
                            type=EventType.AUDIO_CHUNK,
                            data={"data": encoded, "format": "mp3"},
                        )
                    )
            except Exception as exc:
                log.error("tts_error", session_id=session.session_id, error=str(exc))
                await event_queue.put(
                    PipelineEvent(
                        type=EventType.ERROR,
                        data={"code": "tts_failed", "message": str(exc)},
                    )
                )

        # Run LLM and TTS concurrently
        await asyncio.gather(_llm_to_tts(), _tts_from_queue())

        # Finalise
        full_response = "".join(llm_full_text)
        session.history.add_assistant(full_response)

        await event_queue.put(
            PipelineEvent(
                type=EventType.LLM_COMPLETE,
                data={"text": full_response, "token_count": metrics.total_tokens},
            )
        )
        await event_queue.put(PipelineEvent(type=EventType.AUDIO_COMPLETE))

        # Emit final metrics
        metrics.log_summary(session.session_id)
        await event_queue.put(
            PipelineEvent(type=EventType.METRICS, data=metrics.to_dict())
        )
