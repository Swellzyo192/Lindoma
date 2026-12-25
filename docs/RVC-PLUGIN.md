# RVC: optional local audio plugin (experimental, phase 1)

## Intended architecture

Twitch/YouTube → current filters and FIFO → existing TTS → optional audio
postprocessor → common volume/device/playback. No reimplementation of the
TTS engines. The test chat uses the same postprocessing boundary; the original
voice catalog previews and experimental headless HTTP API remain unmodified.
The RVC plugin is disabled by default; live use is separate explicit opt-in.
A failure can play the original unconverted voice only when explicitly chosen.
A cancelled result is never played.

## Set up the compatible local server

This candidate contains the Lindoma adapter, not RVC inference weights or
an RVC server, installer, Python runtime or GPU drivers. It implements the
documented [Simple RVC API file-upload conversion contract](https://github.com/uziproj/rvc/blob/main/DOCUMENTATION.md#step-2a-convert-audio-file-upload).
No support is claimed for arbitrary other RVC web UIs/protocols. The
server and model must be configured and trusted by the user independently.
Do not start a service on a public interface. Do not expose an unauthenticated
RVC service to a LAN, browser origins or the Internet. Use literal loopback,
keep its dependencies updated, and choose a model whose voice use is permitted.
The external server is not a security sandbox; even a localhost service could
record or forward the audio. Disable server egress and protect its endpoints
if local-only handling is required. Read its own documentation and licensing.

1. Prepare a trusted, compatible RVC server (for example the Simple RVC API),
   bind it to 127.0.0.1 with a chosen port. Prepare its feature/pitch models
   offline in advance; no automatic installation is performed by Lindoma.
2. Independently load a reviewed RVC v2 voice in that server. Obtain its
   loaded model ID. Never ask Lindoma to execute/download .pth/.pt or to
   pass a path to a model on disk.
3. In Lindoma open Settings → Plugins, enable RVC for test chat, select
   the exact loopback address, port and model ID, save settings. The
   conversion client sends a bounded, metadata-free PCM WAV and the loaded
   model ID in fixed query parameters to /api/v1/convert (multipart upload contains only WAV); pitch 0, RMVPE,
   output WAV, retrieval index rate 0 (no arbitrary index paths).
4. Generate the same text twice in test chat using an installed local TTS,
   once with RVC, once without. Compare clarity, first-audio latency and
   Stop. Only then enable RVC for live separately.

Offline mode blocks the connector completely because the external runtime's
own behavior cannot be enforced by Lindoma. Synthesized audio necessarily
contains spoken chat content: the plugin does not get the original text,
account/credentials, message metadata, file paths or HTTP proxy configuration.

## Protocol and fail-closed boundaries

- Explicit known built-in adapter, no disk discovery or import of arbitrary
  entry points. Future plugins should use similarly scoped data-only
  interfaces, signed reviewed release artifacts, explicit permissions.
- Only literal 127.0.0.1 / ::1, integer port, fixed upload route, bounded ID.
  No model management, command, upload-by-path, redirect, proxy, cookies
  across calls, auth from environment, retries, or remote host.
- Validate RIFF/PCM mono 16-bit, 8–96 kHz and duration, strip metadata.
  16 MiB / 60 s cap; checked response type, exact container and duration
  ratio; send and receive only bounded audio data. HTTP has an absolute
  deadline and cancellation. The external server might still be computing
  after the client disconnects; a client cannot guarantee a server-side kill.
- One active client conversion per process. Stop/cancel discards old results
  and prevents playback. No background remote requests on application startup.
- Default on error: do not play an unconverted clip. Opt-in original fallback
  is separate; no implicit cloud TTS fallback or retry.

## Future phases

1. Test the actual server with authorized RVC model; verify output formats,
   20–100 messages, audio latency, RAM/VRAM, 30 min alongside OBS, disconnect,
   timeout and Stop ≤1 s. The first implementation converts whole phrases,
   not streaming chunks. Target +500 ms warmed GPU, not a measured SLA.
2. A separately distributed pinned RVC runtime after upstream code/weights/
   licenses and isolation review. Allow only specific approved model formats,
   no arbitrary deserialization. Add sample test, GPU/CPU selection, pitch
   and other bounded controls only after the actual backend is measured.
3. Consider streaming/short chunks and a documented extension SDK. No
   general-purpose Python hook marketplace without permissions, isolation,
   verified installation and independent review.

Status: functional protocol adapter under test, not a self-contained RVC
engine. Native Windows and real RVC model inference must be validated before
describing the plugin as stable.

The upstream server implementation uses query parameters, not multipart form fields for model_id etc. This is checked against its [actual endpoint source](https://github.com/uziproj/rvc/blob/main/rvc/api/app.py). Its temporary files and model downloads are the server’s own responsibility, not controlled by Lindoma.

### Отдельная библиотека RVC-голосов

После сохранения включённого плагина в главном рабочем пространстве
появляется вкладка «Голоса RVC». Она содержит отдельные именованные
закладки предварительно загруженных моделей (до 100) с endpoint и
model ID. Добавьте название и ID, либо оставьте ID пустым, чтобы
сохранить текущий; выберите закладку и перейдите в тестовый чат.
Удаление закладки не удаляет файлы или модели на внешнем сервере.
Выбор проверяет, что плагин включён, endpoint совпадает, запись существует;
атомарно меняет только ID модели, не TTS-голос, громкость или live-флаг.
Вкладка скрывается при выключении; закладки сохраняются. Никаких
сетевых запросов, поиска по диску или загрузки весов для списка закладок.
