# Local speech latency experiment (#96)

Run from the checkout, with its Python. Neither command installs a model or sends data anywhere.

- `python scripts/benchmark_stream_queue.py --runs 5 --messages 20` uses the real local intake, filter, queue, scheduler and completion path with a throwaway profile. The source is synthetic; the model and audio device are stand-ins. Three groups: one first message per simulated cold setup, warm messages at 20 ms intervals, and warm bursts. The sink accepts bytes in memory; it makes no sound. No effects run. This checks instrumentation, not Silero or the performance of a streamer's PC.
- `python scripts/profile_stream_latency.py export.jsonl --phase warm` summarizes a controlled run's exported diagnostics (Settings → Diagnostics). Use separate fresh diagnostic captures for cold start and for an already-prepared voice. The label is supplied by the operator, never inferred from the first event in an arbitrary export. Do not label a mixed or unknown capture cold/warm.

**Interpretation:** Percentiles use empirical nearest rank (n, p50, p95). For n < 20, p95 is the largest observation. Missing samples are omitted, not replaced by zero. Drop counts use individual events, not repeated cumulative health snapshots. Exports may cover only a tail; these are observations, not lifetime totals. Timing rows describe completed speech and exclude failures and interrupted playback; check the event counts alongside them.

- `queue_wait_ms`: local message receipt to start of rendering, including any wait for model preparation. With prefetch, rendering can overlap playback.
- `synthesis_ms`: time spent rendering. `rvc_ms`: processing-hook envelope (near zero with no hook); a field alone doesn't prove RVC actually ran.
- `audio_open_ms`: device open when the native player reports it. `first_write_ms`: playback start to first accepted block. `latency_ms`: local message receipt to the same block. Neither includes upstream time before local receipt, and neither measures acoustic onset.
- `playback.completed_ms`: start to return of completed playback. `manual.*.first_write_ms` is measured from the manual request, unlike the stream's playback-relative first write. Preparation and manual-stage measurements use successful events only. Timings overlap, so don't sum their percentiles.

For an actual comparison, keep the build, voice, input cadence, device, effects and OBS state fixed. Test a genuinely cold model separately from a retained warm one and record the sample count. Do not interpret a first-write number as proof of audible output on Windows. This tool does not change logging, production behavior or the release gate.
