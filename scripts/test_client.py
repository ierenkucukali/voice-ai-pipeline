#!/usr/bin/env python3
"""
CLI test client — sends a WAV file (or mic audio) through the pipeline
and prints a real-time transcript + metrics to the terminal.

Usage
─────
    # Send a WAV file
    python scripts/test_client.py --file tests/fixtures/hello.wav

    # Interactive mic (requires sounddevice)
    python scripts/test_client.py --mic

    # Custom server
    python scripts/test_client.py --file audio.wav --url ws://localhost:8000/ws/voice
"""

import argparse
import asyncio
import json
import struct
import sys
import wave
from pathlib import Path

import websockets
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

console = Console()


async def send_wav_file(ws, path: str) -> None:
    """Read a WAV file and stream it as PCM-16 chunks over WebSocket."""
    with wave.open(path, "rb") as wf:
        n_channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        sample_width = wf.getsampwidth()

        if sample_width != 2:
            console.print("[red]Only 16-bit WAV supported[/red]")
            return

        console.print(
            f"  Audio: [cyan]{Path(path).name}[/cyan] | "
            f"{sample_rate} Hz | {n_channels} ch | "
            f"{wf.getnframes() / sample_rate:.1f}s"
        )

        chunk_samples = int(sample_rate * 0.1)  # 100ms chunks
        chunk_bytes = chunk_samples * n_channels * sample_width

        while True:
            data = wf.readframes(chunk_samples)
            if not data:
                break

            # Downmix to mono if stereo
            if n_channels == 2:
                samples = struct.unpack(f"<{len(data)//2}h", data)
                mono = [(samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)]
                data = struct.pack(f"<{len(mono)}h", *mono)

            await ws.send(data)
            await asyncio.sleep(0.08)  # simulate real-time

    # Signal end of audio
    await ws.send(json.dumps({"type": "audio.commit"}))


async def run_client(url: str, audio_path: str) -> None:
    """Connect to the voice WebSocket and stream audio."""
    console.print(f"\n[bold]Connecting to[/bold] [cyan]{url}[/cyan]")

    transcript_text = ""
    response_text = ""
    metrics = {}

    try:
        async with websockets.connect(url, ping_interval=None) as ws:
            console.print("[green]✓ Connected[/green]\n")

            # Start streaming in background
            stream_task = asyncio.create_task(send_wav_file(ws, audio_path))

            async for message in ws:
                if not isinstance(message, str):
                    continue
                try:
                    msg = json.loads(message)
                except json.JSONDecodeError:
                    continue

                mtype = msg.get("type", "")

                if mtype == "session.created":
                    console.print(f"  Session: [dim]{msg.get('session_id', '')}[/dim]")

                elif mtype == "speech.started":
                    console.print("\n  [yellow]▶ Speech detected[/yellow]")

                elif mtype == "speech.ended":
                    console.print("  [yellow]■ Speech ended — transcribing…[/yellow]")

                elif mtype == "transcript.final":
                    transcript_text = msg.get("text", "")
                    stt_ms = msg.get("stt_ms", "?")
                    console.print(f"\n  [bold cyan]You:[/bold cyan] {transcript_text}")
                    console.print(f"  [dim]STT: {stt_ms} ms[/dim]")

                elif mtype == "llm.token":
                    token = msg.get("token", "")
                    response_text += token
                    print(token, end="", flush=True)

                elif mtype == "llm.complete":
                    print()  # newline after streaming tokens
                    console.print(f"\n  [bold green]Assistant:[/bold green] {msg.get('text', '')}")

                elif mtype == "audio.chunk":
                    # In CLI mode we don't play audio — just count bytes
                    pass

                elif mtype == "audio.complete":
                    console.print("  [dim]Audio playback complete[/dim]")

                elif mtype == "metrics":
                    metrics = msg
                    _print_metrics(metrics)
                    break  # Done with this turn

                elif mtype == "error":
                    console.print(f"\n  [red]Error: {msg.get('code')} — {msg.get('message')}[/red]")
                    break

            stream_task.cancel()

    except (ConnectionRefusedError, OSError):
        console.print(f"[red]✗ Connection refused. Is the server running at {url}?[/red]")
        sys.exit(1)


def _print_metrics(m: dict) -> None:
    table = Table(title="Pipeline Latency", border_style="bright_black", show_header=True)
    table.add_column("Stage",    style="bold")
    table.add_column("Latency",  justify="right", style="cyan")

    if m.get("stt_ms"):       table.add_row("STT (Whisper)",  f"{m['stt_ms']:.0f} ms")
    if m.get("llm_ttft_ms"):  table.add_row("LLM TTFT",       f"{m['llm_ttft_ms']:.0f} ms")
    if m.get("tts_ttfb_ms"):  table.add_row("TTS TTFB",       f"{m['tts_ttfb_ms']:.0f} ms")
    if m.get("e2e_ms"):       table.add_row("[bold]E2E[/bold]", f"[bold]{m['e2e_ms']:.0f} ms[/bold]")

    console.print()
    console.print(table)


def main() -> None:
    parser = argparse.ArgumentParser(description="Voice AI Pipeline CLI test client")
    parser.add_argument("--file", required=True, help="Path to WAV file to send")
    parser.add_argument(
        "--url",
        default="ws://localhost:8000/ws/voice",
        help="WebSocket server URL",
    )
    args = parser.parse_args()

    if not Path(args.file).exists():
        console.print(f"[red]File not found: {args.file}[/red]")
        sys.exit(1)

    asyncio.run(run_client(args.url, args.file))


if __name__ == "__main__":
    main()
