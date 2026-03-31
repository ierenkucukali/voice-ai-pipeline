"""
OpenAI LLM Engine with streaming inference.

Key design decisions
─────────────────────
  • Uses AsyncOpenAI (native asyncio) — no thread executor needed.
  • Streams tokens one-by-one via an async generator.
  • Maintains a rolling conversation history for multi-turn sessions.
  • Tracks TTFT (time-to-first-token) — the primary latency KPI for LLMs.

Streaming matters here because:
  The pipeline can begin TTS synthesis on the first complete sentence
  while the LLM is still generating the rest of the response.
  This parallelism typically saves 300-600 ms in E2E latency.
"""

import asyncio
from collections import deque
from typing import AsyncIterator, Optional

import structlog
from openai import AsyncOpenAI

from backend.config import Settings
from backend.utils.metrics import PipelineMetrics, now

log = structlog.get_logger(__name__)

# Number of conversation turns to keep in context
MAX_HISTORY_TURNS = 10


class OpenAILLM:
    """
    Streaming LLM engine backed by OpenAI chat completions.

    Usage
    ─────
        llm = OpenAILLM(settings)
        async for token in llm.generate_stream(transcript, history, metrics):
            send_to_tts(token)
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Optional[AsyncOpenAI] = None

    # ── Lifecycle ──────────────────────────────────────────────────────────

    def build_client(self) -> None:
        """Initialise the AsyncOpenAI client (called once at startup)."""
        if not self._settings.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Add it to your .env file and restart."
            )
        kwargs = {"api_key": self._settings.openai_api_key}
        if self._settings.openai_base_url:
            kwargs["base_url"] = self._settings.openai_base_url
        self._client = AsyncOpenAI(**kwargs)
        log.info("openai_client_ready", model=self._settings.openai_model)

    @property
    def client(self) -> AsyncOpenAI:
        if self._client is None:
            self.build_client()
        return self._client  # type: ignore[return-value]

    # ── Streaming generation ───────────────────────────────────────────────

    async def generate_stream(
        self,
        user_text: str,
        history: Optional[list[dict]] = None,
        metrics: Optional[PipelineMetrics] = None,
        system_prompt: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """
        Stream LLM tokens as an async generator.

        Parameters
        ──────────
        user_text    : The latest user utterance (transcribed speech).
        history      : Previous conversation turns [{"role": ..., "content": ...}].
        metrics      : Optional PipelineMetrics to record TTFT.
        system_prompt: Override the default system prompt if provided.

        Yields
        ──────
        str — individual tokens / text deltas from the model.
        """
        messages = self._build_messages(user_text, history, system_prompt)

        log.debug("llm_request", model=self._settings.openai_model, turns=len(messages))

        if metrics:
            metrics.llm_start_at = now()

        first_token = True
        try:
            stream = await self.client.chat.completions.create(
                model=self._settings.openai_model,
                messages=messages,
                max_tokens=self._settings.max_tokens,
                temperature=self._settings.temperature,
                stream=True,
            )

            async for chunk in stream:
                delta = chunk.choices[0].delta.content
                if not delta:
                    continue

                if first_token and metrics:
                    metrics.llm_first_token_at = now()
                    first_token = False
                    log.debug(
                        "llm_first_token",
                        ttft_ms=round(metrics.llm_ttft_ms or 0, 1),
                    )

                if metrics:
                    metrics.total_tokens += 1

                yield delta

        except Exception as exc:
            log.error("llm_stream_error", error=str(exc))
            raise

        finally:
            if metrics:
                metrics.llm_end_at = now()
                log.debug(
                    "llm_complete",
                    total_ms=round(metrics.llm_total_ms or 0, 1),
                    tokens=metrics.total_tokens,
                )

    # ── Helpers ───────────────────────────────────────────────────────────

    def _build_messages(
        self,
        user_text: str,
        history: Optional[list[dict]],
        system_prompt: Optional[str],
    ) -> list[dict]:
        """Assemble the messages array for the chat completions API."""
        prompt = system_prompt or self._settings.system_prompt
        messages: list[dict] = [{"role": "system", "content": prompt}]

        # Include recent conversation history (trim to limit context window)
        if history:
            messages.extend(history[-MAX_HISTORY_TURNS * 2 :])

        messages.append({"role": "user", "content": user_text})
        return messages


class ConversationHistory:
    """
    Rolling conversation history for multi-turn voice sessions.

    Stores alternating user/assistant turns. Automatically trims
    when exceeding MAX_HISTORY_TURNS to prevent unbounded token growth.
    """

    def __init__(self, max_turns: int = MAX_HISTORY_TURNS) -> None:
        self._max_turns = max_turns
        self._turns: deque[dict] = deque(maxlen=max_turns * 2)

    def add_user(self, text: str) -> None:
        self._turns.append({"role": "user", "content": text})

    def add_assistant(self, text: str) -> None:
        self._turns.append({"role": "assistant", "content": text})

    def to_list(self) -> list[dict]:
        return list(self._turns)

    def clear(self) -> None:
        self._turns.clear()

    def __len__(self) -> int:
        return len(self._turns)
