# Observability & Monitoring Guide

> This guide documents how the Voice AI Pipeline is instrumented for production observability: distributed tracing, metrics collection, and structured logging.

## Table of Contents

1. [Architecture](#architecture)
2. [OpenTelemetry Integration](#opentelemetry-integration)
3. [Prometheus Metrics](#prometheus-metrics)
4. [Using Traces in Code](#using-traces-in-code)
5. [Viewing Metrics](#viewing-metrics)
6. [Dashboards](#dashboards)
7. [Alerting](#alerting)
8. [Best Practices](#best-practices)

---

## Architecture

The observability stack consists of three layers:

```
┌─────────────────────────────────────────────────────────────────┐
│                    Application Code                              │
│  (Uses tracer.start_span(), metrics.record_*(), structlog)      │
└────────────────────────┬────────────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────────────┐
│              OpenTelemetry SDK (local)                            │
│  ├─ TracerProvider (distributed tracing)                         │
│  ├─ MeterProvider (metrics collection)                           │
│  └─ Auto-instrumentation (FastAPI, httpx)                        │
└────────────────┬──────────────────────────┬──────────────────────┘
                 │                          │
        ┌────────▼────────┐      ┌──────────▼──────────┐
        │ Jaeger Exporter │      │ Prometheus Exporter │
        │ (Optional)      │      │ (Built-in)          │
        └────────┬────────┘      └──────────┬──────────┘
                 │                          │
        ┌────────▼────────┐      ┌──────────▼──────────┐
        │  Jaeger UI      │      │  Prometheus Server  │
        │  (Traces)       │      │  (Metrics DB)       │
        └─────────────────┘      └──────────┬──────────┘
                                            │
                                 ┌──────────▼──────────┐
                                 │   Grafana           │
                                 │  (Dashboards)       │
                                 └─────────────────────┘
```

---

## OpenTelemetry Integration

### Setup

The pipeline is instrumented with OpenTelemetry in `backend/observability.py`:

```python
from backend.observability import setup_observability, get_tracer, get_metrics

# In main.py startup:
@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_observability(
        service_name="voice-ai-pipeline",
        jaeger_enabled=False,  # Set to True to enable Jaeger tracing
    )
    await orchestrator.startup()
    yield
    await orchestrator.shutdown()
```

### Auto-Instrumentation

The following libraries are automatically instrumented:

- **FastAPI**: HTTP requests, route parameters, responses
- **httpx**: External API calls (OpenAI, ElevenLabs)

This means you get traces for these automatically, no code required.

---

## Prometheus Metrics

### Available Metrics

#### Request Counters
```
stt_requests_total{model="base", status="success"}     # Total STT requests
llm_requests_total{model="gpt-4o", status="success"}   # Total LLM requests
tts_requests_total{model="turbo_v2_5", status="success"} # Total TTS requests
websocket_connections_total{event="open|close"}        # WebSocket connection lifecycle
```

#### Latency Histograms (milliseconds)
```
stt_latency_ms{model="base"}              # STT inference latency
llm_latency_ms{model="gpt-4o"}            # Full LLM request latency
llm_ttft_ms{model="gpt-4o"}               # LLM time-to-first-token
tts_latency_ms{model="turbo_v2_5"}        # TTS synthesis latency
tts_ttfb_ms{model="turbo_v2_5"}           # TTS time-to-first-byte
e2e_latency_ms                             # End-to-end latency (speech→audio)
```

#### Gauge Metrics
```
active_websocket_connections              # Current active connections
pipeline_queue_depth                       # Pending pipeline tasks
```

#### Token Metrics
```
llm_tokens_generated_total{model="gpt-4o"}  # Total tokens output
llm_tokens_input_total{model="gpt-4o"}      # Total tokens input
```

#### Error Metrics
```
pipeline_errors_total{component="stt", error_type="timeout"}  # Errors by type
```

#### Audio Metrics
```
audio_bytes_received_total      # Total audio bytes from clients
audio_bytes_sent_total          # Total audio bytes to clients
```

### Querying Metrics

Access Prometheus metrics at `http://localhost:8000/metrics` in Prometheus format.

Example PromQL queries:

```promql
# Average STT latency over last 5 minutes
rate(stt_latency_ms_sum[5m]) / rate(stt_latency_ms_count[5m])

# P95 latency for end-to-end
histogram_quantile(0.95, rate(e2e_latency_ms_bucket[5m]))

# Error rate for LLM
rate(llm_requests_total{status="error"}[5m])

# Active connections over time
active_websocket_connections
```

---

## Using Traces in Code

### Basic Span Creation

```python
from backend.observability import get_tracer

tracer = get_tracer("pipeline.stt")

async def transcribe(audio: bytes) -> str:
    with tracer.start_as_current_span("whisper_transcribe") as span:
        span.set_attribute("audio_length_bytes", len(audio))
        span.set_attribute("model", "base")
        
        result = await whisper.transcribe(audio)
        
        span.set_attribute("duration_ms", elapsed_ms)
        span.set_attribute("language", result.language)
        
        return result.text
```

### Automatic Timing with Context Manager

```python
from backend.observability import time_span

async def transcribe(audio: bytes) -> str:
    with time_span("whisper_transcribe", {"model": "base"}) as span:
        result = await whisper.transcribe(audio)
        span.set_attribute("language", result.language)
        return result.text
    # latency_ms is automatically recorded
```

### Recording Metrics Manually

```python
from backend.observability import get_metrics

metrics = get_metrics()

# Record STT
metrics.record_stt(
    model="base",
    latency_ms=340,
    success=True
)

# Record LLM
metrics.record_llm(
    model="gpt-4o",
    latency_ms=1200,
    ttft_ms=280,
    tokens=45,
    success=True
)

# Record TTS
metrics.record_tts(
    model="turbo_v2_5",
    latency_ms=420,
    ttfb_ms=320,
    success=True
)

# Record end-to-end
metrics.record_e2e(latency_ms=940)

# Record errors
metrics.record_error(component="tts", error_type="rate_limit")
```

### Full Example: Pipeline Orchestrator

```python
class PipelineOrchestrator:
    async def run_pipeline(self, audio: bytes) -> str:
        tracer = get_tracer("orchestrator")
        metrics = get_metrics()
        
        with tracer.start_as_current_span("pipeline_run") as pipeline_span:
            # Speech-to-Text
            with time_span("stt", {"model": "base"}) as stt_span:
                transcript = await self.stt.transcribe(audio)
            metrics.record_stt("base", stt_span.latency_ms)
            
            # LLM
            with time_span("llm", {"model": "gpt-4o"}) as llm_span:
                response = await self.llm.generate(transcript)
                ttft_ms = llm_span.ttft_ms  # tracked internally
            metrics.record_llm("gpt-4o", llm_span.latency_ms, ttft_ms, response.tokens)
            
            # TTS
            with time_span("tts", {"model": "turbo_v2_5"}) as tts_span:
                audio_chunks = await self.tts.synthesize(response.text)
            metrics.record_tts("turbo_v2_5", tts_span.latency_ms, tts_span.ttfb_ms)
            
            # Record e2e
            metrics.record_e2e(pipeline_span.latency_ms)
            
            return audio_chunks
```

---

## Viewing Metrics

### 1. Prometheus Endpoint (Built-in)

```bash
curl http://localhost:8000/metrics
```

Returns:
```
# HELP stt_latency_ms Speech-to-text latency (milliseconds)
# TYPE stt_latency_ms histogram
stt_latency_ms_bucket{model="base",le="50"} 0
stt_latency_ms_bucket{model="base",le="100"} 12
stt_latency_ms_bucket{model="base",le="500"} 48
stt_latency_ms_bucket{model="base",le="+Inf"} 50
stt_latency_ms_sum{model="base"} 17250
stt_latency_ms_count{model="base"} 50
```

### 2. Local Prometheus (Optional)

Install and run Prometheus locally to scrape metrics:

```bash
# Download: https://prometheus.io/download/
./prometheus --config.file=prometheus.yml

# Add to prometheus.yml:
scrape_configs:
  - job_name: 'voice-pipeline'
    static_configs:
      - targets: ['localhost:8000']
```

Then browse to `http://localhost:9090`.

### 3. Jaeger Tracing (Optional)

Enable Jaeger for distributed tracing:

```python
setup_observability(
    jaeger_enabled=True,
    jaeger_host="localhost",
    jaeger_port=6831,
)
```

Then run Jaeger:

```bash
docker run -d \
  -p 6831:6831/udp \
  -p 16686:16686 \
  jaegertracing/all-in-one
```

Browse to `http://localhost:16686`.

---

## Dashboards

### Grafana Setup

```bash
# Run Grafana
docker run -d -p 3000:3000 grafana/grafana

# Add Prometheus datasource:
# URL: http://prometheus:9090
```

### Recommended Dashboard Panels

1. **Latency Overview**
   - P50, P90, P95 end-to-end latency
   - STT latency by model
   - LLM TTFT by model
   - TTS TTFB by model

2. **Throughput**
   - Requests/sec per component
   - Tokens/sec (LLM)
   - Audio bytes/sec (sent/received)

3. **Errors**
   - Error rate by component
   - Error type distribution
   - 5xx response rate

4. **Connections**
   - Active WebSocket connections
   - Connection duration distribution
   - Pipeline queue depth

---

## Alerting

### Recommended Alerts

```yaml
groups:
  - name: voice_pipeline
    rules:
      # Latency
      - alert: HighSTTLatency
        expr: histogram_quantile(0.95, stt_latency_ms) > 500
        for: 5m
        annotations:
          summary: "STT p95 latency > 500ms"

      - alert: HighE2ELatency
        expr: histogram_quantile(0.95, e2e_latency_ms) > 1500
        for: 5m
        annotations:
          summary: "E2E latency degradation"

      # Errors
      - alert: HighErrorRate
        expr: rate(pipeline_errors_total[5m]) > 0.01
        for: 5m
        annotations:
          summary: "Error rate > 1%"

      # Health
      - alert: NoActiveConnections
        expr: active_websocket_connections == 0
        for: 10m
        annotations:
          summary: "No active connections (might be normal)"

      # Queue
      - alert: LargeQueueDepth
        expr: pipeline_queue_depth > 100
        for: 2m
        annotations:
          summary: "Pipeline queue backing up"
```

---

## Best Practices

### 1. **Always Use Context Managers**
```python
# ✅ Good
with time_span("my_operation") as span:
    result = do_work()
    span.set_attribute("result", result)

# ❌ Avoid: Manual timing is error-prone
start = time.time()
result = do_work()
elapsed = time.time() - start
```

### 2. **Be Specific with Attributes**
```python
# ✅ Good
span.set_attribute("model", "gpt-4o")
span.set_attribute("temperature", 0.7)
span.set_attribute("max_tokens", 256)

# ❌ Avoid: Vague attributes
span.set_attribute("data", str(config))
```

### 3. **Record Metrics at the Right Level**
- **Per-request metrics** → Use counters and histograms
- **Gauges** → Only for point-in-time values (connections, queue depth)
- **Tags/labels** → Model, status, error_type (don't put user IDs)

### 4. **Privacy & Security**
```python
# ❌ Bad: Leaks user data
span.set_attribute("user_id", user_id)
span.set_attribute("transcript", "secret content...")

# ✅ Good: Only metadata
span.set_attribute("transcript_length", len(transcript))
span.set_attribute("language_code", "en")
```

### 5. **Use Structured Logging**
```python
# Instead of:
print(f"STT took {latency_ms}ms for {model}")

# Use:
log.info("stt_complete", model=model, latency_ms=latency_ms)
```

This integrates with OpenTelemetry context.

### 6. **Sampling in High-Traffic**
```python
# Don't trace 100% of requests in production
# Instead, sample (e.g., 10% of requests)
if random.random() < 0.1:
    with trace_span("request") as span:
        ...
```

---

## Troubleshooting

### Metrics Not Appearing

```bash
# Check endpoint
curl http://localhost:8000/metrics

# Verify setup was called
# Check logs for "observability_initialized"

# Ensure metrics are being recorded
from backend.observability import get_metrics
metrics = get_metrics()
metrics.record_stt("base", 340, True)
```

### Traces Not Showing in Jaeger

```bash
# Verify Jaeger is running
docker ps | grep jaeger

# Check Jaeger logs
docker logs <jaeger_container>

# Verify exporter is configured
setup_observability(jaeger_enabled=True, jaeger_host="localhost")
```

### High Memory Usage

The Prometheus exporter stores metrics in memory. To reduce:
- Lower histogram bucket counts
- Increase scrape interval
- Use metric filtering (only scrape needed metrics)

---

## References

- [OpenTelemetry Python Docs](https://opentelemetry.io/docs/instrumentation/python/)
- [Prometheus Metric Types](https://prometheus.io/docs/concepts/metric_types/)
- [Jaeger Documentation](https://www.jaegertracing.io/docs/)
- [Grafana Dashboards](https://grafana.com/grafana/dashboards/)

---

**Last Updated**: 2026-03-31  
**Version**: 1.0
