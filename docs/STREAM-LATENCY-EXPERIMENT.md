# Stream latency experiment (#96, 0.5.4 sandbox)

Use the checkout's development interpreter. Neither command needs a model, a connected chat or an audio device.

**Controlled real run:** Export diagnostics from Lindoma, then run
`python scripts/profile_stream_latency.py diagnostics.jsonl --phase warm`.
Capture cold and warm runs separately; omit the phase if unknown. The label is supplied by the operator. The tool outputs counts and nearest-rank p50/p95 for completed synthesis (by engine), playback duration and voice effects if present. It discards identifiers, timestamps, text and unknown fields. Unknown engines or drop reasons use fixed labels. It counts individual drop events, not cumulative snapshots.

The 0.5.4 exporter has no first device write, queue-wait, model-load or acoustic-onset timing. Do not infer these from playback duration, correlate anonymous rows, or add stage percentiles. Absent observations are omitted, not zero. Counts describe only the supplied file; rotation may truncate a session. Input is bounded to 8 MiB, 1 MiB per line, 8192 records; larger runs should be split before analysis.

**Synthetic scheduler trial:** `python scripts/benchmark_stream_queue.py --runs 5 --messages 20`.
The real controller starts with a synthetic listener, injected engine and in-memory player in a temporary profile. Timing starts just before the local chat callback and ends when the injected player receives its bytes. The harness asserts FIFO, successful completion and no drops. It uses the release's default prepare-ahead, a simulated 3 ms synthesis and 4 ms playback tail. One first-message trial adds a simulated 12 ms load; warm input arrives after the dummy engine is ready, at 20 ms intervals or in a burst. Results include scheduler contention. For fewer than 20 samples, p95 is the maximum.

Stop, stale-message handling and cancellation belong to the separate runtime regression tests, not to the FIFO benchmark (which disables TTL). These synthetic timings do **not** measure real Piper/Silero performance, OS audio submission, hardware output, resource usage, upstream delivery or a human hearing speech. No release gate or runtime logging changes.

## Current and last-session queue health

Settings → Diagnostics → Refresh queue summary displays the latest 256 observations per
stage, with sample count, p50 and p95. Recorded drop counts and cancelled turns describe
the session; a skipped current turn can appear in both counts. Pending includes the current
message. The summary resets on Start, not when opened. No message text or identifiers enter
the timing samples. Summaries are written to the existing log on each health tick and when the
session ends (also before exporting an active session), and survive export as `stream_latency_summary` and `stream_turn_summary`.
These are rolling snapshots, not additional individual observations: never sum or average
their percentiles or cancellation counters. The original event-level export is unchanged.

- **Local intake:** the local listener callback through filtering and admission on the owner
  loop. Messages rejected by the input-size guard before admission are not timed.
- **Wait for turn:** the same pause-aware clock used by queue TTL, excluding voice loading
  and deliberate pauses. It measures the wait until the worker claims a message, not the
  actual time to synthesis start when preparing ahead.
- **Voice preparation:** the successful worker voice-load call, not earlier startup work.
- **Synthesis:** the existing measured synthesis duration of consumed speech, including fallback
  if applicable. A prefetched result discarded before its turn is not counted. Effect
  timings remain separate in the existing export, and can be analyzed by the profiling helper.
- **Playback to first write:** starts before decoding/opening the native output and ends when
  its first non-empty audio block's write call succeeds. Device retries count only the first
  success. Injected players do not produce this sample.
- **Intake to first write:** local callback through the successful write, including real
  elapsed wait, voice loading after intake and pauses. This excludes upstream chat/network delay
  and buffering after the write. It does not measure physical audible onset.
- **Completed playback:** only successful, uninterrupted returns from the player, using the
  existing playback duration. A turn cancelled after a successful write still has that write
  sample, but no completion sample.

The observations overlap and have different sample populations. Do not add stage percentiles.
Queue behaviour and the existing pause/age/sounded-delay calculation are unchanged. Windows
audible output, real engine throughput, cancellation under OBS load and upstream chat latency
require separate native measurements.
