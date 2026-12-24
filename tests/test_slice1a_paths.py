"""Slice 1A: active UserDataPaths (_CURRENT) visible to engines; smoke hook off by default."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from lindoma import user_paths
from lindoma.user_paths import UserDataPaths, apply_user_paths

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _reset_current():
    user_paths._CURRENT = None
    yield
    user_paths._CURRENT = None


def test_portable_engines_cache_inside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    apply_user_paths(UserDataPaths(root=root, portable=True))
    from lindoma.tts.piper_engine import PiperEngine
    from lindoma.tts.kokoro_engine import KokoroEngine

    p = PiperEngine()
    k = KokoroEngine()
    assert str(p._cache_dir).startswith(str(root))
    assert str(k._cache_dir).startswith(str(root))


def test_engine_cache_equals_catalog_constants(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    apply_user_paths(UserDataPaths(root=root, portable=True))
    from lindoma.core import voice_downloader as vd
    from lindoma.tts.piper_engine import PiperEngine
    from lindoma.tts.kokoro_engine import KokoroEngine

    assert PiperEngine()._cache_dir == vd.PIPER_CACHE_DIR
    assert KokoroEngine()._cache_dir == user_paths.current().kokoro_cache_dir


def test_isolated_home_no_new_profile_entries(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    pre = {p.relative_to(home) for p in home.rglob("*")}
    apply_user_paths(UserDataPaths(root=root, portable=True))
    from lindoma.tts.piper_engine import PiperEngine
    from lindoma.tts.kokoro_engine import KokoroEngine

    PiperEngine()
    KokoroEngine()
    post = {p.relative_to(home) for p in home.rglob("*")}
    assert post == pre


def test_profile_mode_standard_paths(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    user_paths._CURRENT = None
    from lindoma.tts.piper_engine import PiperEngine

    assert PiperEngine()._cache_dir == home / ".cache" / "lindoma" / "piper"


def test_smoke_hook_off_by_default():
    """Without LINDOMA_GUI_SMOKE the GUI prints no marker and does not exit by itself."""
    env = {k: v for k, v in __import__("os").environ.items() if k != "LINDOMA_GUI_SMOKE"}
    env["QT_QPA_PLATFORM"] = "offscreen"
    try:
        r = subprocess.run(
            [sys.executable, "-m", "lindoma.cli", "--gui"],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(ROOT),
        )
        failed = False
    except subprocess.TimeoutExpired:
        failed = True
    assert failed, "обычный старт GUI завершился сам — хук не no-op"
