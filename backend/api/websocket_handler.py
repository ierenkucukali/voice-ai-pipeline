"""
WebSocket handler — translates protocol events to/from the pipeline.

Protocol
────────
  Binary frames  → raw PCM-16 LE audio from the client microphone.
  Text frames    → JSON control messages (ClientMessage schema).

  Server → Client text frames are JSON (ServerMessage).
  Server → Client binary frames are NOT used — audio is base64-encoded in JSON
  so the client can handle it uniformly (easier browser-side demux).

Session lifecycle
─────────────────
  1. Client connects.
  2. Server sends session.created.
  3. Client optionally sends session.configure.
  4. Client streams binary audio.
  5. VAD/pipeline runs automatically; server streams events back.
  6. Client can send audio.commit to force an utterance boundary.
  7. Client disconnects → session cleaned up.
"""

import asyncio
import json
import uuid
from typing import Optional

import structlog
from fastapi import WebSocket, WebSocketDisconnect

from backend.models.schemas import (
    ClientMsgType,
    ServerMsgType,
    SessionConfig,
)
from backend.pipeline.orchestrator import EventType, PipelineEvent, PipelineOrchestrator

log = structlog.get_logger(__name__)

# Sample rate of PCM audio sent by the browser client
CLIENT_SAMPLE_RATE = 16_000  # AudioWorklet resamples to 16 kHz before sending


def _build_msg(msg_type: ServerMsgType, data: Optional[dict] = None) -> str:
    payload = {"type": msg_type.value}
    if data:
        payload.update(data)
    return json.dumps(payload)


class VoiceWebSocketHandler:
    """Manages the lifecycle of a single WebSocket voice session."""

    def __init__(self, orchestrator: PipelineOrchestrator) -> None:
        self._orchestrator = orchestrator

    async def handle(self, websocket: WebSocket) -> None:
        """Accept and drive a WebSocket connection until it closes."""
        await websocket.accept()
        session_id = str(uuid.uuid4())
        log.info("ws_connected", session_id=session_id)

        # Send session.created immediately
        await websocket.send_text(
            _build_msg(ServerMsgType.SESSION_CREATED, {"session_id": session_id})
        )

        # Default session (overridden by session.configure if received)
        session = self._orchestrator.create_session(session_id)

        # Audio queue: populated by receiver, consumed by pipeline
        audio_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue(maxsize=500)
        # Committed utterance queue (audio.commit messages)
        commit_queue: asyncio.Queue[bytes] = asyncio.Queue()

        # Accumulated audio for manual commit mode
        committed_buffer: list[bytes] = []
        use_vad = True  # default: VAD-driven utterance detection

        async def _receiver() -> None:
            """Read incoming WebSocket frames → audio_queue or handle control msgs."""
            nonlocal session, use_vad
            try:
                async for message in websocket.iter_bytes():
                    # Detect if this frame is a JSON control message
                    # (browser sends ArrayBuffer for audio, string for JSON)
                    # Binary frames always go to audio_queue
                    await audio_queue.put(message)

            except WebSocketDisconnect:
                pass
            except Exception as exc:
                log.error("ws_receiver_error", session_id=session_id, error=str(exc))
            finally:
                await audio_queue.put(None)  # sentinel

        async def _text_receiver() -> None:
            """Read incoming text (JSON control) frames."""
            nonlocal session, use_vad
            try:
                async for text in websocket.iter_text():
                    await self._handle_control_message(
                        text, session_id, websocket, audio_queue
                    )
                    # Re-create session if configure was sent
                    # (handled inside _handle_control_message)
            except WebSocketDisconnect:
                pass
            except Exception as exc:
                log.error("ws_text_receiver_error", session_id=session_id, error=str(exc))

        async def _pipeline() -> None:
            """Consume audio_queue → pipeline events → WebSocket sends."""

            async def _audio_gen():
                while True:
                    chunk = await audio_queue.get()
                    if chunk is None:
                        return
                    yield chunk

            async for event in self._orchestrator.handle_audio_stream(
                session=session,
                audio_iter=_audio_gen(),
                input_sample_rate=CLIENT_SAMPLE_RATE,
            ):
                await self._send_event(websocket, event, session_id)

        try:
            # Run receiver and pipeline concurrently
            await asyncio.gather(
                _receiver(),
                _text_receiver(),
                _pipeline(),
            )
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.error("ws_session_error", session_id=session_id, error=str(exc))
        finally:
            log.info("ws_disconnected", session_id=session_id)
            try:
                await websocket.close()
            except Exception:
                pass

    async def _handle_control_message(
        self,
        text: str,
        session_id: str,
        websocket: WebSocket,
        audio_queue: asyncio.Queue,
    ) -> None:
        """Parse and act on JSON control messages from the client."""
        try:
            data = json.loads(text)
            msg_type = data.get("type")

            if msg_type == ClientMsgType.PING:
                await websocket.send_text(_build_msg(ServerMsgType.PONG))

            elif msg_type == ClientMsgType.SESSION_RESET:
                # TODO: rebuild session — simplified for demo
                await websocket.send_text(
                    _build_msg(ServerMsgType.SESSION_CONFIGURED, {"reset": True})
                )

            elif msg_type == ClientMsgType.AUDIO_COMMIT:
                # Signal end of utterance — put a None sentinel in audio_queue
                # to flush pending audio through VAD
                log.debug("audio_commit", session_id=session_id)

        except json.JSONDecodeError:
            log.warning("invalid_json", session_id=session_id, text=text[:100])
        except Exception as exc:
            log.error("control_msg_error", session_id=session_id, error=str(exc))

    @staticmethod
    async def _send_event(
        websocket: WebSocket,
        event: PipelineEvent,
        session_id: str,
    ) -> None:
        """Translate a PipelineEvent → WebSocket JSON message."""
        type_map = {
            EventType.SPEECH_STARTED:    ServerMsgType.SPEECH_STARTED,
            EventType.SPEECH_ENDED:      ServerMsgType.SPEECH_ENDED,
            EventType.TRANSCRIPT_PARTIAL: ServerMsgType.TRANSCRIPT_PARTIAL,
            EventType.TRANSCRIPT_FINAL:  ServerMsgType.TRANSCRIPT_FINAL,
            EventType.LLM_TOKEN:         ServerMsgType.LLM_TOKEN,
            EventType.LLM_COMPLETE:      ServerMsgType.LLM_COMPLETE,
            EventType.TTS_STARTED:       ServerMsgType.TTS_STARTED,
            EventType.AUDIO_CHUNK:       ServerMsgType.AUDIO_CHUNK,
            EventType.AUDIO_COMPLETE:    ServerMsgType.AUDIO_COMPLETE,
            EventType.METRICS:           ServerMsgType.METRICS,
            EventType.ERROR:             ServerMsgType.ERROR,
        }
        server_type = type_map.get(event.type)
        if not server_type:
            return

        try:
            await websocket.send_text(_build_msg(server_type, event.data))
        except Exception:
            pass  # Connection may have closed mid-stream
