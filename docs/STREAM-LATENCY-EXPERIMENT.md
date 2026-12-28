# Stream latency experiment (#96, 0.5.4 sandbox)

Use the checkout's development interpreter. Neither command needs a model, a connected chat or an audio device.

**Controlled real run:** Export diagnostics from Lindoma, then run
`python scripts/profile_stream_latency.py diagnostics.jsonl --phase warm`.
Capture cold and warm runs separately; omit the phase if unknown. The label is supplied by the operator. The tool outputs counts and nearest-rank p50/p95 for completed synthesis (by engine), playback duration and voice effects if present. It discards identifiers, timestamps, text and unknown fields. Unknown engines or drop reasons use fixed labels. It counts individual drop events, not cumulative snapshots.

The 0.5.4 exporter has no first device write, queue-wait, model-load or acoustic-onset timing. Do not infer these from playback duration, correlate anonymous rows, or add stage percentiles. Absent observations are omitted, not zero. Counts describe only the supplied file; rotation may truncate a session. Input is bounded to 8 MiB, 1 MiB per line, 8192 records; larger runs should be split before analysis.

**Synthetic scheduler trial:** `python scripts/benchmark_stream_queue.py --runs 5 --messages 20`.
The real controller starts with a synthetic listener, injected engine and in-memory player in a temporary profile. Timing starts just before the local chat callback and ends when the injected player receives its bytes. The harness asserts FIFO, successful completion and no drops. It uses the release's default prepare-ahead, a simulated 3 ms synthesis and 4 ms playback tail. One first-message trial adds a simulated 12 ms load; warm input arrives after the dummy engine is ready, at 20 ms intervals or in a burst. Results include scheduler contention. For fewer than 20 samples, p95 is the maximum.

Stop, stale-message handling and cancellation belong to the separate runtime regression tests, not to the FIFO benchmark (which disables TTL). These synthetic timings do **not** measure real Piper/Silero performance, OS audio submission, hardware output, resource usage, upstream delivery or a human hearing speech. No release gate or runtime logging changes.
