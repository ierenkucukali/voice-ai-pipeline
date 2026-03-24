"""
Benchmark Suite — measures latency of each pipeline component independently.

Usage
─────
    python -m benchmarks.benchmark_suite
    python -m benchmarks.benchmark_suite --runs 20 --output benchmarks/results/latest.json
    python -m benchmarks.benchmark_suite --component stt   # single component

Outputs a rich table and optionally a JSON file with percentile stats.
"""

import argparse
import asyncio
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from rich.console import Console
from rich.table import Table

from backend.config import get_settings
from backend.pipeline.llm.openai_llm import OpenAILLM
from backend.pipeline.stt.whisper_stt import WhisperSTT
from backend.pipeline.tts.elevenlabs_tts import ElevenLabsTTS

console = Console()
settings = get_settings()


# ─── Benchmark result ─────────────────────────────────────────────────────────


@dataclass
class BenchmarkResult:
    component: str
    description: str
    latencies_ms: list[float] = field(default_factory=list)

    @property
    def p50(self) -> float:
        return float(np.percentile(self.latencies_ms, 50))

    @property
    def p90(self) -> float:
        return float(np.percentile(self.latencies_ms, 90))

    @property
    def p95(self) -> float:
        return float(np.percentile(self.latencies_ms, 95))

    @property
    def mean(self) -> float:
        return float(np.mean(self.latencies_ms))

    @property
    def stdev(self) -> float:
        return float(np.std(self.latencies_ms))

    def to_dict(self) -> dict:
        return {
            "component":   self.component,
            "description": self.description,
            "runs":        len(self.latencies_ms),
            "mean_ms":     round(self.mean, 1),
            "p50_ms":      round(self.p50, 1),
            "p90_ms":      round(self.p90, 1),
            "p95_ms":      round(self.p95, 1),
            "stdev_ms":    round(self.stdev, 1),
        }


# ─── Audio fixture generation ─────────────────────────────────────────────────


def generate_speech_audio(duration_s: float = 3.0, sample_rate: int = 16_000) -> bytes:
    """
    Generate synthetic speech-like audio (voiced noise) for benchmarking.
    In practice you'd use a real .wav file — this keeps the benchmark self-contained.
    """
    t = np.linspace(0, duration_s, int(sample_rate * duration_s), endpoint=False)
    # Mix of formant-like frequencies to simulate voiced speech
    audio = (
        0.4 * np.sin(2 * np.pi * 150 * t)    # fundamental
        + 0.3 * np.sin(2 * np.pi * 300 * t)  # F1
        + 0.2 * np.sin(2 * np.pi * 900 * t)  # F2
        + 0.1 * np.random.randn(len(t))       # noise floor
    )
    audio = np.clip(audio, -1.0, 1.0)
    return (audio * 32767).astype(np.int16).tobytes()


# ─── Component benchmarks ─────────────────────────────────────────────────────


async def benchmark_stt(runs: int = 10) -> BenchmarkResult:
    """Measure Whisper transcription latency (audio-end → transcript)."""
    result = BenchmarkResult("STT", f"faster-whisper/{settings.whisper_model_size}/{settings.whisper_device}/{settings.whisper_compute_type}")
    stt = WhisperSTT(settings)
    await stt.load()

    audio_pcm = generate_speech_audio(duration_s=3.0)

    console.print(f"  Running {runs} STT trials…", style="dim")
    for i in range(runs):
        t0 = time.monotonic()
        await stt.transcribe(audio_pcm, input_sample_rate=16_000)
        result.latencies_ms.append((time.monotonic() - t0) * 1000)
        console.print(f"    [{i+1}/{runs}] {result.latencies_ms[-1]:.0f} ms", style="dim")

    return result


async def benchmark_llm(runs: int = 10) -> BenchmarkResult:
    """Measure LLM time-to-first-token (TTFT) with a short prompt."""
    result = BenchmarkResult("LLM TTFT", f"openai/{settings.openai_model}/streaming")
    llm = OpenAILLM(settings)
    llm.build_client()

    test_prompt = "Say exactly three words."

    console.print(f"  Running {runs} LLM TTFT trials…", style="dim")
    for i in range(runs):
        t0 = time.monotonic()
        first_token_time = None
        async for _ in llm.generate_stream(test_prompt):
            if first_token_time is None:
                first_token_time = (time.monotonic() - t0) * 1000
            break  # Only measure TTFT, not full generation
        result.latencies_ms.append(first_token_time or 0)
        console.print(f"    [{i+1}/{runs}] {result.latencies_ms[-1]:.0f} ms TTFT", style="dim")

    return result


async def benchmark_tts(runs: int = 10) -> BenchmarkResult:
    """Measure ElevenLabs TTS time-to-first-byte (TTFB)."""
    result = BenchmarkResult("TTS TTFB", f"elevenlabs/{settings.elevenlabs_model_id}/websocket")
    tts = ElevenLabsTTS(settings)

    test_text = "Hello, how can I help you today?"

    async def _single_token_stream(text: str):
        for word in text.split():
            yield word + " "

    console.print(f"  Running {runs} TTS TTFB trials…", style="dim")
    for i in range(runs):
        t0 = time.monotonic()
        first_byte_time = None
        try:
            async for chunk in tts.synthesize_stream(_single_token_stream(test_text)):
                if first_byte_time is None:
                    first_byte_time = (time.monotonic() - t0) * 1000
                break  # Only measure TTFB
        except Exception as exc:
            console.print(f"    [{i+1}/{runs}] FAILED: {exc}", style="red")
            continue
        result.latencies_ms.append(first_byte_time or 0)
        console.print(f"    [{i+1}/{runs}] {result.latencies_ms[-1]:.0f} ms TTFB", style="dim")

    return result


# ─── Report rendering ─────────────────────────────────────────────────────────


def render_table(results: list[BenchmarkResult]) -> None:
    table = Table(
        title="🚀 Voice AI Pipeline — Latency Benchmarks",
        show_header=True,
        header_style="bold cyan",
        border_style="bright_black",
    )
    table.add_column("Component",    style="bold white",   min_width=12)
    table.add_column("Config",       style="dim",          min_width=30)
    table.add_column("Runs",         justify="right",      style="dim")
    table.add_column("Mean (ms)",    justify="right",      style="yellow")
    table.add_column("p50 (ms)",     justify="right",      style="green")
    table.add_column("p90 (ms)",     justify="right",      style="cyan")
    table.add_column("p95 (ms)",     justify="right",      style="red")

    for r in results:
        if not r.latencies_ms:
            continue
        table.add_row(
            r.component,
            r.description,
            str(len(r.latencies_ms)),
            f"{r.mean:.0f}",
            f"{r.p50:.0f}",
            f"{r.p90:.0f}",
            f"{r.p95:.0f}",
        )

    console.print()
    console.print(table)

    # E2E estimate
    components_with_data = [r for r in results if r.latencies_ms]
    if len(components_with_data) >= 2:
        e2e_estimate = sum(r.p50 for r in components_with_data)
        console.print(f"\n  Estimated E2E p50 (sum of components): [bold cyan]{e2e_estimate:.0f} ms[/bold cyan]")
        console.print(
            "  [dim]Note: actual E2E is lower due to streaming parallelism "
            "(LLM+TTS overlap).[/dim]\n"
        )


# ─── CLI entrypoint ───────────────────────────────────────────────────────────


async def main() -> None:
    parser = argparse.ArgumentParser(description="Voice AI pipeline latency benchmarks")
    parser.add_argument("--runs", type=int, default=10, help="Number of benchmark runs per component")
    parser.add_argument("--component", choices=["stt", "llm", "tts", "all"], default="all")
    parser.add_argument("--output", type=str, help="Save results to JSON file")
    args = parser.parse_args()

    console.print("\n[bold cyan]Voice AI Pipeline — Latency Benchmark Suite[/bold cyan]")
    console.print(f"  Whisper: [cyan]{settings.whisper_model_size}[/cyan] | "
                  f"LLM: [cyan]{settings.openai_model}[/cyan] | "
                  f"TTS: [cyan]{settings.elevenlabs_model_id}[/cyan]\n")

    results: list[BenchmarkResult] = []

    if args.component in ("stt", "all"):
        console.print("[bold]Benchmarking STT (Whisper)…[/bold]")
        results.append(await benchmark_stt(args.runs))

    if args.component in ("llm", "all"):
        console.print("[bold]Benchmarking LLM TTFT (OpenAI)…[/bold]")
        results.append(await benchmark_llm(args.runs))

    if args.component in ("tts", "all"):
        console.print("[bold]Benchmarking TTS TTFB (ElevenLabs)…[/bold]")
        results.append(await benchmark_tts(args.runs))

    render_table(results)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w") as f:
            json.dump(
                {
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "config": {
                        "whisper_model": settings.whisper_model_size,
                        "llm_model": settings.openai_model,
                        "tts_model": settings.elevenlabs_model_id,
                    },
                    "results": [r.to_dict() for r in results],
                },
                f,
                indent=2,
            )
        console.print(f"  Results saved to [cyan]{args.output}[/cyan]\n")


if __name__ == "__main__":
    asyncio.run(main())
