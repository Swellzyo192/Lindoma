# Dialog-Fit — Lindoma 0.5.0

Baseline: private Hardware-Performance build `1b1e52449a1e`.

The audio settings deep link could horizontally pan the simple-mode scroll area to a control after the contents had grown wider than the viewport. Long audio device names and multi-button rows also enlarged the minimum content width. The initial dialog dimensions did not account for the monitor work area.

- Fit initial dimensions of the main window, simple mode, Settings, catalog and Twitch/custom-catalog dialogs to the current monitor work area, in Qt logical pixels (no double DPI scaling).
- Stack simple-mode authentication/recommendation actions, wrap headings/captions, bound audio combo size hints, expose full device/voice strings in tooltips, and navigate to the requested control vertically. Keep Start/Stop visible. The form's horizontal scrolling is not artificially suppressed.
- Wrap long form rows in appearance, stress and plugin settings. General settings can scroll vertically when the work area is short.
- Add four PyQt6/pytest regression cases for the audio deep link with a long device name at widths 420, 490, 600, and 800 logical pixels.

Verification: widget-level Qt5/Linux offscreen compatibility smoke, using real widget geometry and synthetic endpoint data: 16 combinations of RU/EN, 100/150% scale, 420/490/600/960 widths showed zero horizontal scroll range/offset. All nine Settings pages were exercised at short dialog sizes. The existing Linux regression group ran 201 tests (193 passed, eight skipped); PyQt6, pytest and native Windows are absent in this environment, so the new pytest cases were not executed here. No physical audio output or CUDA test was performed. No voice model or dependency changed in this patch.
