"""An isolated portable launch keeps every write inside the root.

This is the end-to-end counterpart of ``test_user_paths.py``. Those tests pin the
*contract* of :class:`UserDataPaths`; this one exercises the actual *wiring* -
``apply_user_paths`` + ``VoiceRegistry`` injection + the settings writers - and
asserts that a ``--portable <root>`` launch writes NOTHING outside ``root``.
"""

from __future__ import annotations

from pathlib import Path

from lindoma.user_paths import UserDataPaths, apply_user_paths
from lindoma.voices.registry import VoiceRegistry

# Every constant apply_user_paths re-points, restored so the override does not leak.
_TOUCHED = [
    ("lindoma.core.audio_devices", "SETTINGS_PATH"),
    ("lindoma.core.voice_settings", "SETTINGS_PATH"),
    ("lindoma.core.message_filters", "SETTINGS_PATH"),
    ("lindoma.core.voice_downloader", "PIPER_CACHE_DIR"),
    ("lindoma.core.voice_downloader", "PREVIEWS_DIR"),
    ("lindoma.core.voice_downloader", "CONFIG_DIR"),
    ("lindoma.core.voice_downloader", "VOICE_INDEX_COPY"),
]


def _snapshot():
    import importlib

    saved = []
    for mod_name, attr in _TOUCHED:
        mod = importlib.import_module(mod_name)
        saved.append((mod, attr, getattr(mod, attr)))
    return saved


def _restore(saved):
    for mod, attr, value in saved:
        setattr(mod, attr, value)


class TestIsolatedPortableLaunch:
    def test_all_writes_stay_inside_root(self, tmp_path):
        saved = _snapshot()
        try:
            root = tmp_path / "Lindoma Portable"  # spaces on purpose
            up = UserDataPaths(root=root, portable=True)
            apply_user_paths(up)

            from lindoma.core import voice_settings

            voice_settings.save_voice_tuning("voice-1", 0.8, 1.1)

            reg = VoiceRegistry(user_paths=up)
            reg._save_cache()

            produced = [p for p in tmp_path.rglob("*") if p.is_file()]
            assert produced, "expected the launch to write at least one file"
            for p in produced:
                assert p.is_relative_to(root), f"{p} escaped the portable root"

            assert (root / "config" / "settings.json").is_file()
            assert (root / "config" / "cache" / "voice_cache.json").is_file()
        finally:
            _restore(saved)

    def test_settings_writer_uses_injected_path(self, tmp_path):
        saved = _snapshot()
        try:
            root = tmp_path / "root"
            up = UserDataPaths(root=root, portable=True)
            apply_user_paths(up)

            from lindoma.core import voice_settings

            assert up.settings_file == voice_settings.SETTINGS_PATH
            voice_settings.save_voice_tuning("v", 1.0, 1.0)
            assert up.settings_file.is_file()
            assert up.settings_file.is_relative_to(root)
        finally:
            _restore(saved)

    def test_registry_cache_dir_follows_user_paths(self, tmp_path):
        root = tmp_path / "root"
        up = UserDataPaths(root=root, portable=True)
        reg = VoiceRegistry(user_paths=up)
        assert reg._cache_file == up.registry_cache_dir / "voice_cache.json"
        assert reg._cache_file.is_relative_to(root)
