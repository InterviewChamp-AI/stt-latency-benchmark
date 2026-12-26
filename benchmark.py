#!/usr/bin/env python3
"""
Standalone reproducible streaming STT latency & partial-cadence benchmark.

Measures what actually drives perceived "real-time feel" in live transcription:
  - first_partial_ms:   time from audio start -> first partial event
  - partial_cadence_ms: median interval between consecutive partial events
  - total_partials:     how many partial updates emitted across the clip
  - final_latency_ms:   time from audio end -> final transcript event
  - total_finals:       number of final transcript events received

Requires zero secrets hardcoded — set SPEECHMATICS_API_KEY in your environment.
Optionally pass --audio path/to/16khz-mono.wav (otherwise uses OS TTS if available).

Run:
    python benchmark.py --audio sample.wav
    python benchmark.py --self-check   # dry-run metrics math check (no API key needed)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

DEFAULT_PROMPT = (
    "Tell me about a time you handled a difficult production incident. "
    "What tradeoffs did you consider. How did you communicate with stakeholders."
)


def load_wav_pcm(wav_path: Path) -> bytes:
    """Read a 16 kHz mono 16-bit PCM WAV file."""
    with wave.open(str(wav_path), "rb") as w:
        framerate = w.getframerate()
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        if framerate != 16000 or channels != 1 or sampwidth != 2:
            raise ValueError(
                f"Expected 16kHz mono 16-bit PCM WAV, got {framerate}Hz / {channels}ch / {sampwidth * 8}bit"
            )
        return w.readframes(w.getnframes())


def synthesize_windows_sapi(prompt: str) -> bytes:
    """Generate a deterministic 16kHz mono PCM clip via Windows SAPI."""
    wav_path = Path(tempfile.gettempdir()) / "stt_bench_prompt.wav"
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f'$s.SetOutputToWaveFile("{wav_path.as_posix()}"); '
        f'$s.Speak("{prompt}")'
    )
    subprocess.run(["powershell", "-Command", ps], check=True, capture_output=True)
    return load_wav_pcm(wav_path)


def pcm_chunks(pcm_bytes: bytes, chunk_ms: int = 100, sample_rate: int = 16000, sample_width: int = 2):
    """Yield paced PCM byte chunks."""
    bytes_per_ms = (sample_rate * sample_width) // 1000
    chunk_size = bytes_per_ms * chunk_ms
    for offset in range(0, len(pcm_bytes), chunk_size):
        yield pcm_bytes[offset : offset + chunk_size]


def analyze_events(provider: str, events: list[tuple[str, str, float]], start_ts: float, pcm_len: int) -> dict:
    partials = [e for e in events if e[0] == "partial"]
    finals = [e for e in events if e[0] == "final"]
    errors = [e for e in events if e[0] == "error"]
    audio_duration_s = pcm_len / (16000 * 2)

    first_partial_ms = (partials[0][2] - start_ts) * 1000 if partials else None
    cadence_ms = None
    if len(partials) >= 2:
        intervals = [(partials[i + 1][2] - partials[i][2]) * 1000 for i in range(len(partials) - 1)]
        cadence_ms = statistics.median(intervals)

    final_latency_ms = None
    final_text = ""
    if finals:
        audio_end_ts = start_ts + audio_duration_s
        final_latency_ms = max(0.0, (finals[-1][2] - audio_end_ts) * 1000)
        final_text = " ".join(f[1] for f in finals)

    return {
        "provider": provider,
        "audio_duration_s": round(audio_duration_s, 2),
        "first_partial_ms": round(first_partial_ms) if first_partial_ms is not None else None,
        "partial_cadence_ms": round(cadence_ms) if cadence_ms is not None else None,
        "total_partials": len(partials),
        "total_finals": len(finals),
        "final_latency_ms": round(final_latency_ms) if final_latency_ms is not None else None,
        "final_transcript": final_text[:300],
        "errors": [e[1] for e in errors[:3]],
    }


async def bench_speechmatics(pcm_bytes: bytes) -> dict:
    api_key = os.environ.get("SPEECHMATICS_API_KEY")
    if not api_key:
        raise RuntimeError("SPEECHMATICS_API_KEY environment variable is not set.")

    from speechmatics.rt import (
        AsyncClient,
        AudioEncoding,
        AudioFormat,
        ConversationConfig,
        OperatingPoint,
        ServerMessageType,
        TranscriptionConfig,
    )

    events: list[tuple[str, str, float]] = []
    start_ts = time.monotonic()
    client = AsyncClient(api_key=api_key)

    def _handler(is_final: bool):
        def inner(msg):
            meta = msg.get("metadata") if isinstance(msg, dict) else getattr(msg, "metadata", None)
            text = (meta.get("transcript") if isinstance(meta, dict) else getattr(meta, "transcript", "")) or ""
            text = text.strip()
            if text:
                events.append(("final" if is_final else "partial", text, time.monotonic()))
        return inner

    client.on(ServerMessageType.ADD_PARTIAL_TRANSCRIPT, _handler(False))
    client.on(ServerMessageType.ADD_TRANSCRIPT, _handler(True))
    client.on(ServerMessageType.ERROR, lambda m: events.append(("error", str(m), time.monotonic())))

    config = TranscriptionConfig(
        language="en",
        operating_point=OperatingPoint.ENHANCED,
        max_delay=2.0,
        max_delay_mode="flexible",
        enable_partials=True,
        conversation_config=ConversationConfig(end_of_utterance_silence_trigger=1.5),
    )
    audio_format = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)

    async def run():
        await client.start_session(transcription_config=config, audio_format=audio_format)
        for chunk in pcm_chunks(pcm_bytes):
            await client.send_audio(chunk)
            await asyncio.sleep(0.1)
        await client.stop_session()

    await asyncio.wait_for(run(), timeout=30)
    return analyze_events("speechmatics", events, start_ts, len(pcm_bytes))


def self_check() -> None:
    """Verify metric calculation math without calling any external API."""
    t0 = 100.0
    fake_events = [
        ("partial", "Tell", t0 + 0.5),
        ("partial", "Tell me", t0 + 0.875),
        ("partial", "Tell me about", t0 + 1.25),
        ("final", "Tell me about a time.", t0 + 3.4),
    ]
    pcm_len = 2 * 16000 * 2  # 2.0s audio
    result = analyze_events("synthetic", fake_events, t0, pcm_len)
    assert result["first_partial_ms"] == 500
    assert result["partial_cadence_ms"] == 375
    assert result["total_partials"] == 3
    assert result["final_latency_ms"] == 1400
    print("Self-check passed:", json.dumps(result, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Streaming STT latency & partial-cadence benchmark")
    parser.add_argument("--audio", type=Path, help="Path to 16kHz mono 16-bit PCM WAV file")
    parser.add_argument("--out", type=Path, default=Path("results.json"), help="Output JSON path")
    parser.add_argument("--self-check", action="store_true", help="Run offline math check and exit")
    args = parser.parse_args()

    if args.self_check:
        self_check()
        return

    pcm = load_wav_pcm(args.audio) if args.audio else synthesize_windows_sapi(DEFAULT_PROMPT)
    res = asyncio.run(bench_speechmatics(pcm))
    args.out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
