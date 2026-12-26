# Streaming STT Latency & Partial-Cadence Benchmark

**Author:** InterviewChamp.AI Team (`team@interviewchamp.ai`)  
**License:** MIT  
**Related product:** <https://interviewchamp.ai/download> · <https://interviewchamp.ai/interview-copilot>

A lightweight, reproducible Python harness for measuring what actually drives perceived "real-time feel" in streaming speech-to-text APIs: **partial-transcript cadence** (how often words update on screen), not just first-partial latency.

## Why Partial Cadence Matters

In a single 9.84s controlled clip test (`historical-results-2026-04-14.json`), first-partial latency was within ~600 ms across providers, but **median partial cadence** differed by **8.7×**:

| Provider | 1st Partial | Partial Cadence | Total Partials | Final Latency | Full Clip Captured |
|---|---:|---:|---:|---:|:---:|
| Speechmatics RT v2 (enhanced) | 1,644 ms | **375 ms** | 24 | 1,495 ms | Yes |
| Deepgram Nova-3 | 1,325 ms | **1,097 ms** | 7 | 877 ms | Yes |
| AssemblyAI v3 (u3-rt-pro) | 1,043 ms | **3,281 ms** | 3 | — | No (turn-boundary design) |

*Historical note:* These numbers reflect a single April 2026 synthetic TTS clip. Real-world audio with accents, overlap, and background noise will vary. We publish the harness so anyone can re-run it on their own WAV files.

## Quickstart

```bash
# Offline math sanity check (no API key required)
python benchmark.py --self-check

# Run against Speechmatics RT v2 with your own 16kHz mono 16-bit WAV
export SPEECHMATICS_API_KEY="your-key-here"
python benchmark.py --audio sample.wav --out results.json
```

## Honest Limitations

- Single-speaker utterances only; multi-turn crosstalk is not measured here.
- No automated WER scoring included yet (bring your own reference transcript).
- Historical comparison values are dated `2026-04-14` and provider SDKs evolve rapidly.
