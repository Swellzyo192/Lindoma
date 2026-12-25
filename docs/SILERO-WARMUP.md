# Silero warm-up and first-message diagnosis (Lindoma 0.5.0)

Baseline: Test-Volume `b40d05c72d56`. On the user's Windows CPU setup, the first Silero v5.6 phrase took approximately one minute after submission. This was the user's observation, not an instrumented result. No CUDA or RVC was configured.

## Changes

The Test Chat now starts background warm-up of the selected installed official Silero RU/CIS model. It retains the user's draft and keeps the editor responsive; Speak is enabled when the preparation completes. The preparation uses the existing runtime integrity hash, verified weights, isolated process, selected computation policy and fixed local test sentence. The generated nonzero WAV is checked and discarded, never played or sent to a service. CPU/CIS use the synthetic probe; CUDA reuses the already validated GPU handshake. The same worker and model instance are retained for actual synthesis. No model download, automatic installation, inference of third-party packages, or weaker integrity check is introduced. One prepare/synthesis owns the existing engine gate and audition lease; Stop, changing away, another session, and cancellation do not permit conflicting use. Failed preparation leaves an explicit status and the existing user-controlled retry path. The app does not force the expensive model load on main-window startup.

This shifts the unavoidable cold work to voice selection while the user is typing. It does not claim that a 60-second physical cold model load has become instantaneous. Changing model family/configuration or stopping active inference can require a new cold startup. After the ready status, the first submitted phrase should take the ordinary warm synthesis path; every phrase still completes its WAV before playback.

## Diagnostic report

After selecting Silero, wait for the ready status, then submit the same short phrase twice with quiet test gain (0.01%). Export **Settings → Diagnostics**. The report now includes `silero_prepare_stage` durations (hardware_plan, integrity, worker_spawn, GPU probe if applicable, warm_probe and total), and `manual_tts_stage` durations (engine_ready, synthesis, plugin, request_to_play, playback_return, first_write). `first_write` is submission to first accepted PortAudio block; it does not measure speaker/DAC onset or leading PCM silence. `playback_return` includes the playback duration. Logging is local and allowlisted, no phrase, model ID, paths, account data or device name is added to the diagnostic export.

## Verification

Protocol tests use actual isolated synthetic child processes and fake WAVs; verify CPU cold initialization is reused by different voices in the same family, cancellation, exclusivity, invalid/silent response, changed family/thread selection, CUDA handshake reuse and metadata privacy. The offscreen Qt5/Linux integration compatibility smoke exercises background prepare success/cancellation and draft retention with a mocked Silero engine. No PyQt6/Windows/native model or real audio device here. New native Qt pytest cases remain to be run on a suitable machine; physical cold and warm latency numbers are not yet measured. The EXE/runtime are unchanged, the actual Silero weights still require the installed package.
