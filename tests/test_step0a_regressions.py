"""STEP 0A regressions: packer exclusion rule and GUI start with --portable."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pack_portable  # noqa: E402


def test_packer_keeps_qt6_bin_dlls():
    p = Path("vendor/site-packages/PyQt6/Qt6/bin/Qt6Core.dll")
    assert not pack_portable._skip(p)


def test_packer_skips_console_scripts_bin():
    p = Path("vendor/site-packages/bin/uvicorn.exe")
    assert pack_portable._skip(p)


def test_packer_keeps_record():
    p = Path("vendor/site-packages/cffi-2.1.1.dist-info/RECORD")
    assert not pack_portable._skip(p)


def test_packer_keeps_package_logs_dir():
    p = Path("vendor/site-packages/opentelemetry/logs/__init__.py")
    assert not pack_portable._skip(p)


def test_gui_portable_starts(tmp_path: Path) -> None:
    """The window opens with --portable and the process exits cleanly."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LINDOMA_GUI_SMOKE="1")
    result = subprocess.run(
        [sys.executable, "-m", "lindoma.cli", "--gui", "--portable", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(ROOT),
        check=False,
    )
    assert result.returncode == 0, result.stderr[-500:]
    assert "GUI_READY" in result.stdout
    assert "visible=True" in result.stdout
