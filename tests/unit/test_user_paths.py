"""G2 regression: the user-data paths object is the single source of truth.

Before G2, ten modules each hard-coded their own ``Path.home()`` location, so
``--portable <root>`` relocated nothing but the bundle. These tests pin the
contract of :class:`lindoma.user_paths.UserDataPaths`:

* portable mode  -> every user-data path lives under the given root;
* profile mode   -> the historical ``~/.config/lindoma`` / ``~/.cache/lindoma``
  layout is preserved exactly (a normal launch must not move anything);
* the module itself never calls ``Path.home()`` except to build the profile
  fallback, so no consumer can bypass it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lindoma.user_paths import UserDataPaths


# -- portable mode ---------------------------------------------------------


class TestPortableMode:
    def test_every_path_is_under_root(self, tmp_path):
        root = tmp_path / "Lindoma Portable"  # spaces on purpose (G2 regression)
        up = UserDataPaths(root=root, portable=True)

        paths = [
            up.root,
            up.config_dir,
            up.cache_dir,
            up.log_dir,
            up.settings_file,
            up.calibration_file,
            up.voice_index_file,
            up.registry_cache_dir,
            up.env_file,
            up.piper_cache_dir,
            up.previews_dir,
            up.kokoro_cache_dir,
            up.edge_cache_dir,
        ]
        for p in paths:
            assert p.is_relative_to(root), f"{p} is not under {root}"

    def test_portable_flag_and_root(self, tmp_path):
        up = UserDataPaths(root=tmp_path, portable=True)
        assert up.portable is True
        assert up.root == tmp_path

    def test_subdir_layout(self, tmp_path):
        up = UserDataPaths(root=tmp_path, portable=True)
        assert up.config_dir == tmp_path / "config"
        assert up.cache_dir == tmp_path / "cache"
        assert up.log_dir == tmp_path / "logs"
        assert up.env_file == tmp_path / ".env"
        assert up.piper_cache_dir == tmp_path / "cache" / "piper"
        assert up.previews_dir == tmp_path / "cache" / "previews"
        assert up.kokoro_cache_dir == tmp_path / "cache" / "kokoro"
        assert up.edge_cache_dir == tmp_path / "cache"

    def test_ensure_dirs_creates_top_level(self, tmp_path):
        root = tmp_path / "fresh"
        up = UserDataPaths(root=root, portable=True)
        up.ensure_dirs()
        assert up.config_dir.is_dir()
        assert up.cache_dir.is_dir()
        assert up.log_dir.is_dir()

    def test_str_path_root_accepted(self, tmp_path):
        up = UserDataPaths(root=str(tmp_path / "spaced root"), portable=True)
        assert up.root == tmp_path / "spaced root"
        assert up.settings_file.is_relative_to(tmp_path / "spaced root")


# -- profile mode (previous behaviour, must not move) ----------------------


class TestProfileMode:
    def test_uses_home_config_and_cache(self, tmp_path, monkeypatch):
        fake_home = tmp_path / "home"
        monkeypatch.setattr(Path, "home", lambda: fake_home)

        up = UserDataPaths()  # no root, no portable
        assert up.portable is False
        assert up.config_dir == fake_home / ".config" / "lindoma"
        assert up.cache_dir == fake_home / ".cache" / "lindoma"
        assert up.log_dir == fake_home / ".config" / "lindoma" / "logs"

    def test_profile_file_layout_matches_history(self, tmp_path, monkeypatch):
        fake_home = tmp_path / "home"
        monkeypatch.setattr(Path, "home", lambda: fake_home)

        up = UserDataPaths()
        assert up.settings_file == fake_home / ".config" / "lindoma" / "settings.json"
        assert up.calibration_file == fake_home / ".config" / "lindoma" / "calibration.json"
        assert up.voice_index_file == fake_home / ".config" / "lindoma" / "voice_index.json"
        assert up.registry_cache_dir == fake_home / ".config" / "lindoma" / "cache"
        assert up.piper_cache_dir == fake_home / ".cache" / "lindoma" / "piper"
        assert up.previews_dir == fake_home / ".cache" / "lindoma" / "previews"
        assert up.kokoro_cache_dir == fake_home / ".cache" / "lindoma" / "kokoro"
        assert up.edge_cache_dir == fake_home / ".cache" / "lindoma"

    def test_portable_false_with_root_still_profile(self, tmp_path, monkeypatch):
        # portable=False must ignore the root and use the profile, even if a
        # root is passed (defensive: a stray root must not relocate).
        fake_home = tmp_path / "home"
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        up = UserDataPaths(root=tmp_path / "ignored", portable=False)
        assert up.config_dir == fake_home / ".config" / "lindoma"
        assert up.cache_dir == fake_home / ".cache" / "lindoma"


# -- the module is the single source of truth ------------------------------


class TestNoHomeBypass:
    def test_module_only_touches_home_for_profile_fallback(self):
        import ast
        import inspect

        import lindoma.user_paths as mod

        tree = ast.parse(inspect.getsource(mod))
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "home"
        ]
        # The profile fallback and the explicit shared Silero v5.6 cache are
        # the only allowed home lookups. Preserve their identity, not just a count.
        def owner(call):
            return next(node.name for node in ast.walk(tree)
                        if isinstance(node, ast.FunctionDef) and call in ast.walk(node))
        assert sorted(owner(call) for call in calls) == ["__init__", "silero_cache_for"]
