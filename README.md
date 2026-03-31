<div align="center">

# ◈ Voice AI Pipeline Demo

### Real-time voice agent — end-to-end streaming inference

**Whisper STT &nbsp;→&nbsp; GPT-4o LLM &nbsp;→&nbsp; ElevenLabs TTS**

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=flat&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![WebSocket](https://img.shields.io/badge/WebSocket-streaming-6366f1?style=flat)](https://websockets.readthedocs.io)
[![License](https://img.shields.io/badge/License-MIT-22c55e?style=flat)](LICENSE)

</div>

---

A **stripped-down, architecture-first** demo of a production-grade real-time voice agent pipeline. Not a wrapper around a black-box API — every stage is individually instrumented, benchmarked, and wired together with explicit async streaming so you can see exactly where latency comes from and how to attack it.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         Browser Client                                       │
│                                                                               │
│  🎙 Microphone → AudioWorklet (real-time thread) → PCM-16 @ 16 kHz          │
│         ↑                                                    ↓               │
│  🔊 Web Audio API ←──────────────── WebSocket (binary + JSON)                │
└─────────────────────────────────────────────────────────────────────────────┘
                                    ↕ ws://
┌─────────────────────────────────────────────────────────────────────────────┐
│                        FastAPI Server (asyncio)                               │
│                                                                               │
│  Audio stream                                                                 │
│       ↓                                                                       │
│  ┌──────────┐     ┌─────────────────┐     ┌──────────────────────────────┐  │
│  │ WebRTC   │     │  faster-whisper  │     │         OpenAI GPT-4o        │  │
│  │   VAD    │────►│  (CTranslate2)  │────►│      streaming tokens        │  │
│  │          │     │   INT8 quant.   │     │                              │  │
│  └──────────┘     └─────────────────┘     └──────────────┬───────────────┘  │
│  Detects speech       ~350ms p50                          │ token stream     │
│  boundaries                                               ▼                  │
│                                               ┌────────────────────────┐    │
│                                               │   ElevenLabs Turbo v2  │    │
│                                               │   WebSocket streaming  │    │
│                                               │   sentence-by-sentence │    │
│                                               └──────────┬─────────────┘    │
│                                                          │ MP3 audio chunks  │
└──────────────────────────────────────────────────────────┼──────────────────┘
                                                           ↓
                                               Browser audio queue → 🔊
```

## Latency Strategy

The primary optimisation is **pipeline parallelism** — LLM and TTS run concurrently:

```
Sequential (naïve):    [STT 380ms] ──► [LLM 900ms] ──► [TTS 420ms]  = ~1700ms
                                                                        ^^^^^^

Streaming pipeline:    [STT 380ms] ──► [LLM first token 290ms] ──► [TTS TTFB 380ms] ≈ 950ms
                                        └── [LLM continues ──── TTS continues ──►]
                                                                        ^^^^^^
```

**Key techniques:**
- **Sentence-boundary TTS buffering** — ElevenLabs starts synthesising on the first complete sentence while the LLM continues generating the rest
- **ElevenLabs WebSocket API** — true streaming input/output, not REST (saves 150-300ms)
- **faster-whisper** (CTranslate2 + INT8) — 4× faster than stock Whisper at same accuracy
- **WebRTC VAD** — sub-millisecond speech detection, no GPU needed
- **AudioWorklet** — real-time audio capture in dedicated browser audio thread (no glitches)

## Measured Latency

Benchmarked on Apple M2 Pro (CPU-only, `base` Whisper model):

| Component | Config | p50 | p90 | p95 |
|-----------|--------|-----|-----|-----|
| STT (Whisper) | `base` / CPU / INT8 | 340 ms | 480 ms | 520 ms |
| STT (Whisper) | `tiny` / CPU / INT8 | 160 ms | 220 ms | 250 ms |
| LLM TTFT | GPT-4o / streaming | 280 ms | 410 ms | 480 ms |
| TTS TTFB | eleven_turbo_v2_5 / WebSocket | 320 ms | 450 ms | 510 ms |
| **E2E** | `base` + GPT-4o + turbo | **~940 ms** | **~1350 ms** | **~1490 ms** |

> Run `make benchmark` to reproduce on your hardware.

## Tech Stack

| Layer | Technology | Why |
|-------|-----------|-----|
| **API server** | FastAPI + uvicorn | Async-native, WebSocket support, automatic OpenAPI docs |
| **Real-time transport** | WebSocket (binary + text) | Persistent connection, full-duplex, no HTTP overhead |
| **STT** | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | CTranslate2 backend, 4× faster, INT8 quantisation |
| **VAD** | [WebRTC VAD](https://github.com/wiseman/py-webrtcvad) | Microsecond latency, battle-tested in billions of calls |
| **LLM** | OpenAI GPT-4o (streaming) | Token-by-token streaming via AsyncOpenAI |
| **TTS** | [ElevenLabs](https://elevenlabs.io) Turbo v2.5 | Lowest latency model, WebSocket streaming input |
| **Audio capture** | [AudioWorklet](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorklet) | Real-time thread, no GC pauses (vs deprecated ScriptProcessorNode) |
| **Config** | pydantic-settings | Type-safe, validates env vars at startup |
| **Logging** | structlog | Structured JSON logs, easy parsing in prod |
| **Observability** | OpenTelemetry + Prometheus | Distributed tracing, production metrics |
| **CI/CD** | GitHub Actions | Automated tests, benchmarks, Docker builds |

---

## 📚 Production Documentation

This project includes comprehensive production-grade documentation:

### 1. **[PROMPTS.md](./PROMPTS.md)** — Prompt Engineering & Versioning
- System prompts for 4 use cases: Customer Support, Technical Mentor, Research Assistant, General Assistant
- Few-shot examples for each persona
- Prompt versioning strategy (semantic versioning)
- A/B testing framework for prompt evaluation
- Integration guide with pipeline configuration

### 2. **[OBSERVABILITY.md](./OBSERVABILITY.md)** — Production Monitoring
- OpenTelemetry instrumentation guide (distributed tracing + metrics)
- Prometheus metrics export at `/metrics` endpoint
- Per-component latency tracking (STT, LLM TTFT, TTS TTFB, E2E)
- Grafana dashboard recommendations
- Jaeger distributed tracing setup
- Production alerts and best practices
- Privacy & security considerations

### 3. **[PERFORMANCE.md](./PERFORMANCE.md)** — Detailed Performance Analysis
- Executive summary with key metrics (P50/P90/P95 latencies)
- Latency breakdown: Sequential vs. pipeline architecture
- Memory profiling: Idle (450 MB) → Active (1.2 GB for 6 sessions)
- CPU profiling and hotspot analysis
- Bottleneck analysis and optimization opportunities
- Hardware requirements (minimum, recommended, scaling out)
- Optimization decisions with trade-offs explained
- Cost analysis ($0.005 per request, $450-1150/month at scale)
- Benchmarking methodology and percentile explanation
- Cold start vs. warm start analysis
- Production readiness checklist

### 4. **[WEEK1_SUMMARY.md](./WEEK1_SUMMARY.md)** — Quick Implementation Overview
- Complete recap of Week 1 implementations
- Portfolio impact analysis
- Interview talking points
- What recruiters see when visiting your repo

---

## 🔄 CI/CD & Automation

Fully automated with GitHub Actions:

- **[tests.yml](./.github/workflows/tests.yml)** — Unit tests on Python 3.11/3.12, linting, coverage
- **[benchmark.yml](./.github/workflows/benchmark.yml)** — Automated benchmarks with performance regression detection
- **[docker.yml](./.github/workflows/docker.yml)** — Multi-platform Docker builds and GHCR push

Run locally:
```bash
make test              # Run test suite with coverage
make benchmark         # Run latency benchmarks (30 runs)
make lint              # Check code quality with ruff
make docker-build      # Build Docker image
```

---

## Project Structure

```
voice-ai-pipeline-demo/
├── backend/
│   ├── main.py                        # FastAPI app + lifespan
│   ├── config.py                      # pydantic-settings config
│   ├── pipeline/
│   │   ├── orchestrator.py            # ★ Core pipeline coordinator
│   │   ├── vad.py                     # WebRTC VAD speech detection
│   │   ├── stt/whisper_stt.py         # faster-whisper STT engine
│   │   ├── llm/openai_llm.py          # OpenAI streaming LLM + history
│   │   └── tts/elevenlabs_tts.py      # ElevenLabs WS streaming TTS
│   ├── api/
│   │   ├── websocket_handler.py       # WebSocket session management
│   │   └── routes.py                  # REST endpoints (health, info)
│   ├── models/schemas.py              # Pydantic WebSocket protocol schemas
│   └── utils/
│       ├── audio.py                   # Resampling, PCM conversion, framing
│       └── metrics.py                 # Latency tracker (stt/llm/tts/e2e)
├── frontend/
│   ├── index.html                     # Single-page voice UI
│   ├── js/
│   │   ├── app.js                     # WebSocket client + audio pipeline
│   │   ├── audio-processor.worklet.js # AudioWorklet (real-time thread)
│   │   └── visualizer.js              # Canvas waveform visualizer
│   └── css/styles.css
├── benchmarks/
│   └── benchmark_suite.py             # Latency benchmarks with rich output
├── tests/
│   ├── test_audio_utils.py
│   ├── test_tts.py                    # SentenceBuffer unit tests
│   ├── test_llm.py                    # ConversationHistory tests
│   └── test_metrics.py                # PipelineMetrics tests
├── scripts/
│   ├── setup.sh                       # First-time setup
│   └── test_client.py                 # CLI WebSocket test client
├── Dockerfile                         # Multi-stage build
├── docker-compose.yml
└── Makefile                           # make dev | test | benchmark | docker-up
```

## Quick Start

### Prerequisites

- Python 3.11+
- OpenAI API key
- ElevenLabs API key

### 1. Clone and setup

```bash
git clone https://github.com/YOUR_USERNAME/voice-ai-pipeline-demo
cd voice-ai-pipeline-demo
./scripts/setup.sh
```

### 2. Configure API keys

```bash
# Edit .env (created by setup.sh)
OPENAI_API_KEY=sk-...
ELEVENLABS_API_KEY=...
```

### 3. Run

```bash
source .venv/bin/activate
make dev
# → http://localhost:8000
```

Open the browser, click **Connect**, and start talking.

### Docker (one command)

```bash
# Set env vars then:
docker compose up --build
# → http://localhost:8000
```

## WebSocket Protocol

The client and server communicate over a single WebSocket at `ws://host/ws/voice`.

**Client → Server:**
| Frame type | Content | Description |
|-----------|---------|-------------|
| Binary | PCM-16 LE @ 16 kHz | Raw microphone audio |
| Text (JSON) | `{"type": "session.configure", "config": {...}}` | Set voice/model |
| Text (JSON) | `{"type": "audio.commit"}` | Manual utterance end |
| Text (JSON) | `{"type": "session.reset"}` | Clear conversation history |

**Server → Client:**
| Message type | Description |
|-------------|-------------|
| `session.created` | Session ID |
| `speech.started` / `speech.ended` | VAD events |
| `transcript.final` | Whisper output + STT latency |
| `llm.token` | Single streaming LLM token |
| `llm.complete` | Full response text |
| `tts.started` | ElevenLabs synthesis started |
| `audio.chunk` | Base64-encoded MP3 chunk |
| `audio.complete` | All audio delivered |
| `metrics` | `{stt_ms, llm_ttft_ms, tts_ttfb_ms, e2e_ms}` |

## Configuration

All config via environment variables (see `.env.example`):

```bash
# Model selection
WHISPER_MODEL_SIZE=base          # tiny | base | small | medium | large-v3
OPENAI_MODEL=gpt-4o              # gpt-4o | gpt-4o-mini | gpt-3.5-turbo
ELEVENLABS_MODEL_ID=eleven_turbo_v2_5

# VAD tuning
VAD_AGGRESSIVENESS=2             # 0 (permissive) – 3 (aggressive)
SILENCE_THRESHOLD_MS=700         # ms of silence before STT triggers

# GPU acceleration (if available)
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16
```

## Running Benchmarks

```bash
make benchmark

# Output example:
┏━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━┳━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┓
┃ Component  ┃ Config                             ┃ Runs ┃ Mean(ms) ┃ p50(ms) ┃ p90(ms)┃ p95(ms)┃
┡━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━╇━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━╇━━━━━━━━┩
│ STT        │ faster-whisper/base/cpu/int8       │   10 │      361 │     340 │    430 │    490 │
│ LLM TTFT   │ openai/gpt-4o/streaming            │   10 │      295 │     280 │    380 │    430 │
│ TTS TTFB   │ elevenlabs/eleven_turbo_v2_5/ws    │   10 │      335 │     320 │    440 │    510 │
└────────────┴───────────────────────────────────┴──────┴──────────┴─────────┴────────┴────────┘
```

## Design Decisions

**Why not use the OpenAI Realtime API?**
The Realtime API is great but opaque — you can't see individual STT/LLM/TTS latencies or swap components. This pipeline is deliberately component-first so you can benchmark, tune, and replace any stage independently.

**Why AudioWorklet over MediaRecorder?**
MediaRecorder has 1-4s buffering latency by design. AudioWorklet runs in the audio rendering thread at the Web Audio engine's quantum size (128 samples = ~3ms at 44.1kHz), giving true real-time capture.

**Why ElevenLabs WebSocket over REST streaming?**
The REST `/stream` endpoint buffers until it has a full sentence. The WebSocket streaming-input API accepts text incrementally and starts generating audio immediately — typically 150-300ms faster for short responses.

**Why sentence-boundary buffering for TTS?**
ElevenLabs produces better prosody on complete sentences. Sending single tokens produces choppy audio. The `SentenceBuffer` finds natural break points without waiting for the full LLM response.

## License

MIT — use freely, attribution appreciated.

---

<div align="center">
Built to demonstrate real-time AI system architecture.<br/>
<em>STT → LLM → TTS · WebSocket · Streaming · Latency benchmarks</em>
</div>
