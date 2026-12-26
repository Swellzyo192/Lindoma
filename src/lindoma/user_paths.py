"""Single source of truth for Lindoma *user-data* paths.

Every module that reads or writes user data - settings, calibration, the voice
index, Piper/Kokoro/Edge model caches, preview WAVs, logs and the ``.env``
secret - resolves its location through a :class:`UserDataPaths` instance
instead of calling ``Path.home()`` directly. That is the whole point of G2:
before it, ten different modules each hard-coded their own ``Path.home()``
location, so ``--portable <root>`` relocated nothing but the bundle.

Two modes:

* **profile** (default, no ``--portable``) - the historical layout, unchanged:
  config under ``~/.config/lindoma``, caches under ``~/.cache/lindoma``. A
  normal launch keeps writing to the user profile exactly as before.
* **portable** (``--portable <root>``) - profile-specific data lives under ``<root>``:
  ``<root>/config``, ``<root>/cache``, ``<root>/logs`` and ``<root>/.env``.
  The official Silero v5.6 pack is shared by this OS user across updates.

The object is created **once** (in :func:`lindoma.cli.main`) and injected into
the components that need it, so a single flag relocates the whole application.
It is deliberately dependency-free (only :mod:`pathlib`) so every layer - core,
tts, voices, hardware, ui - can import it without cycles.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["UserDataPaths", "apply_user_paths", "current", "silero_cache_for"]

_CURRENT: UserDataPaths | None = None


def _home() -> Path:
    """The single ``Path.home()`` access point (no-bypass contract)."""
    return Path.home()


def current() -> UserDataPaths:
    """The active :class:`UserDataPaths` for this run (last apply wins).

    Components that must honour ``--portable`` without injection (engines,
    catalog) resolve through this instead of building a fresh profile-mode
    instance, which would silently ignore the flag.
    """
    global _CURRENT
    if _CURRENT is None:
        _CURRENT = UserDataPaths()
    return _CURRENT


def silero_cache_for(voice_id=None, *, paths=None) -> Path:
    """Resolve data only; never enumerate model directories or execute code.

    v5.6 retains the original non-portable profile location in either mode.
    Keep the distinct CIS package relative to the selected profile, never to
    arbitrary model ids. Engine and installer validate exact IDs and hashes.
    """
    if voice_id is None or voice_id in (
        "silero_ru_aidar",
        "silero_ru_baya",
        "silero_ru_kseniya",
        "silero_ru_xenia",
        "silero_ru_eugene",
    ):
        return _home() / ".cache" / "lindoma" / "silero"
    if isinstance(voice_id, str) and voice_id.startswith("silero_cis_ru_"):
        return (paths if paths is not None else current()).cache_dir / "silero"
    raise ValueError("Unknown Silero model family")


class UserDataPaths:
    """Resolve every user-data location for one run of Lindoma.

    Parameters
    ----------
    root:
        Portable root directory. Ignored unless ``portable`` is true.
    portable:
        When true, all user data is placed under ``root``; when false, the
        historical per-user profile locations are used.

    """

    def __init__(self, root: Path | str | None = None, portable: bool = False) -> None:
        self._portable = bool(portable)
        if self._portable and root is not None:
            self._root = Path(root)
            self._config_dir = self._root / "config"
            self._cache_dir = self._root / "cache"
            self._log_dir = self._root / "logs"
        else:
            home = _home()
            self._root = home
            self._config_dir = home / ".config" / "lindoma"
            self._cache_dir = home / ".cache" / "lindoma"
            self._log_dir = self._config_dir / "logs"

    # -- mode / root -------------------------------------------------------

    @property
    def portable(self) -> bool:
        """True when user data is relocated under :attr:`root`."""
        return self._portable

    @property
    def root(self) -> Path:
        """Portable root, or the user home in profile mode."""
        return self._root

    # -- top-level directories --------------------------------------------

    @property
    def config_dir(self) -> Path:
        """Settings, calibration, voice index, registry cache."""
        return self._config_dir

    @property
    def cache_dir(self) -> Path:
        """Root of every model/preview cache."""
        return self._cache_dir

    @property
    def log_dir(self) -> Path:
        """Rotating log files."""
        return self._log_dir

    # -- concrete config files --------------------------------------------

    @property
    def settings_file(self) -> Path:
        return self._config_dir / "settings.json"

    @property
    def calibration_file(self) -> Path:
        return self._config_dir / "calibration.json"

    @property
    def voice_index_file(self) -> Path:
        return self._config_dir / "voice_index.json"

    @property
    def registry_cache_dir(self) -> Path:
        """VoiceRegistry's own ``voice_cache.json`` home (config-side)."""
        return self._config_dir / "cache"

    @property
    def env_file(self) -> Path:
        """The ``.env`` secret file (portable: under root)."""
        return self._root / ".env"

    # -- engine / cache sub-directories -----------------------------------

    @property
    def piper_cache_dir(self) -> Path:
        """Piper ``.onnx``/``.json`` models + their ``.part`` temporaries."""
        return self._cache_dir / "piper"

    @property
    def previews_dir(self) -> Path:
        """Generated preview WAVs for the voice catalog."""
        return self._cache_dir / "previews"

    @property
    def kokoro_cache_dir(self) -> Path:
        """Kokoro ``.bin``/``.json`` models."""
        return self._cache_dir / "kokoro"

    @property
    def edge_cache_dir(self) -> Path:
        """Edge-TTS cache (voice list + synthesized chunks)."""
        return self._cache_dir

    # -- helpers -----------------------------------------------------------

    def ensure_dirs(self) -> None:
        """Create the three top-level directories if missing."""
        for d in (self._config_dir, self._cache_dir, self._log_dir):
            d.mkdir(parents=True, exist_ok=True)

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        mode = "portable" if self._portable else "profile"
        return f"UserDataPaths({mode}, root={self._root!s})"


def apply_user_paths(up: UserDataPaths) -> None:
    """Re-point every module-level user-data constant at ``up``.

    The settings/calibration/cache locations live as module-level constants so
    existing tests can monkeypatch them; this is the portable-mode counterpart
    of that patching. Called once from :func:`lindoma.cli.main` with the single
    injected :class:`UserDataPaths`, so ``--portable <root>`` relocates the whole
    application instead of just the bundle.

    Imports are done lazily inside the function because the target modules import
    :mod:`lindoma.user_paths` themselves — a top-level import here would cycle.
    """
    from lindoma.core import audio_devices, message_filters, voice_downloader, voice_settings
    from lindoma.hardware import scanner

    global _CURRENT
    _CURRENT = up

    audio_devices.SETTINGS_PATH = up.settings_file
    voice_settings.SETTINGS_PATH = up.settings_file
    message_filters.SETTINGS_PATH = up.settings_file

    voice_downloader.PIPER_CACHE_DIR = up.piper_cache_dir
    voice_downloader.PREVIEWS_DIR = up.previews_dir
    voice_downloader.CONFIG_DIR = up.config_dir
    voice_downloader.VOICE_INDEX_COPY = up.voice_index_file

    # Logging follows the same single flag: <root>/logs in portable mode,
    # ~/.config/lindoma/logs otherwise. Bound here so every later get_logger()
    # call writes to the right place without being told where it is.
    from lindoma.core import logger as event_logger

    event_logger.configure_logging(up)
