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


def test_gui_portable_starts_without_typeerror():
    """The window must be created: the process survives to timeout (exec loop),
    not crashes with TypeError.
    """
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "lindoma.cli", "--gui", "--portable", str(ROOT)],
            capture_output=True,
            text=True,
            timeout=20,
            env=env,
            cwd=str(ROOT),
        )
        out = r.stdout + r.stderr
        assert "TypeError" not in out, out[-500:]
        assert r.returncode != 1 or "TypeError" not in out
    except subprocess.TimeoutExpired:
        pass  # окно живёт в exec-цикле — это и есть успех
