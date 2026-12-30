"""Active UserDataPaths (_CURRENT) visible to engines; smoke hook off by default."""

from __future__ import annotations

import os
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
    from lindoma.tts.kokoro_engine import KokoroEngine
    from lindoma.tts.piper_engine import PiperEngine

    p = PiperEngine()
    k = KokoroEngine()
    assert str(p._cache_dir).startswith(str(root))
    assert str(k._cache_dir).startswith(str(root))


def test_engine_cache_equals_catalog_constants(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    apply_user_paths(UserDataPaths(root=root, portable=True))
    from lindoma.core import voice_downloader as vd
    from lindoma.tts.kokoro_engine import KokoroEngine
    from lindoma.tts.piper_engine import PiperEngine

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
    from lindoma.tts.kokoro_engine import KokoroEngine
    from lindoma.tts.piper_engine import PiperEngine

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


# Outlasts the smoke hook (1.5 s).
_OUTLIVE_SMOKE_HOOK = """
import sys
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
from lindoma.cli import main
run = QApplication.exec
def stop():
    print("STILL_RUNNING", flush=True)
    QApplication.exit(7)
def outlive(*_):
    QTimer.singleShot(2500, stop)
    return run()
QApplication.exec = staticmethod(outlive)
sys.exit(main(["--gui", "--portable", sys.argv[1]]))
"""


def test_smoke_hook_off_by_default(tmp_path: Path) -> None:
    """Without LINDOMA_GUI_SMOKE the GUI prints no marker and does not exit by itself."""
    # The first-start question was already answered; test the ordinary event loop.
    profile = UserDataPaths(root=tmp_path, portable=True)
    profile.ensure_dirs()
    profile.settings_file.write_text('{"filters": {"preset_ids": []}}', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "LINDOMA_GUI_SMOKE"}
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, "-c", _OUTLIVE_SMOKE_HOOK, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
        check=False,
    )
    assert result.returncode == 7, result.stderr[-500:]
    assert "STILL_RUNNING" in result.stdout
    assert "GUI_READY" not in result.stdout
