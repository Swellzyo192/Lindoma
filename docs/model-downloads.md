# Trust and validation of speech models

Piper runtime downloads use the official `rhasspy/piper-voices` repository
at a fixed Hugging Face revision (see `lindoma/core/piper_assets.py`). For
the bundled catalog, the expected model sizes and SHA-256 digests come
from that revision's Git LFS tree metadata, and the JSON sizes and
SHA-256 digests were recorded from the configuration bytes at the same
revision. Additional canonical Piper IDs still use the same fixed
repository revision, but have no local digest entry. Local custom models
are not silently updated or deleted when initialization fails. Managed catalog
pairs are checked against the pinned sizes and hashes before they count as
installed; an unchanged file is not rehashed on every catalog scan. Select
Download in the desktop voice catalog to repair a damaged pair. The catalog
uses the same redirect policy, read limits and integrity checks as the runtime.

The local `POST /instances/speak` endpoint never downloads a missing Piper
voice in response to a synthesis request. HTTP 409 with
`detail.code: piper_model_not_ready` means to install or repair the voice
in the catalog for this profile, then retry.

Kokoro catalog downloads use the official `model-files-v1.0` GitHub release.
Both assets must match the pinned byte lengths and SHA-256 values as well as
their bounded data formats. The pins are independently corroborated for the
v1.0 URLs, not upstream signatures. See [Kokoro integrity](kokoro-integrity.md).

Both paths validate HTTPS origin before each redirect, limit redirects and
connect/read idle time, check the per-file transfer deadline and size, and
validate the staged pair before publishing it. Validation failure preserves
the prior complete cache pair; publication has rollback if the second
replace fails. A power loss between the two publishes is not an atomic
filesystem transaction. The cache is expected to be writable by the current
user only. Existing models are local user data, not a permission barrier
against another writer with the same OS identity. Keep the application cache
off shared writable directories.

Silero v5.6 RU is an optional engine with a separate trust boundary. Its
Torch package can execute code when loaded, so only a pinned, verified
upstream model may be opened; an arbitrary local .pt file is not accepted.
See [Silero installation and security](silero.md).

Kokoro is installed explicitly from any Kokoro card in the desktop catalog.
Confirm the shared download (353,746,785 bytes, about 337.4 MiB) once for
all voices. All cards track the same job; cancellation discards staged
files. Neither selecting a voice, previewing it nor starting synthesis
downloads the shared model. On a cold profile, install it before synthesis.

Unknown legacy Piper pairs in the model cache are no longer treated as installed. Import a compatible ONNX/config pair through the desktop catalog so it receives a validated local identity; API playback is restricted to managed pinned Piper IDs.
