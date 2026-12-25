"""Slice 1B: import-time path hygiene and order in cli.main.

Red on the parent (pre-slice).
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_paths_follow_current_after_apply(tmp_path, monkeypatch):
    from lindoma import user_paths

    up = user_paths.UserDataPaths(root=tmp_path, portable=True)
    user_paths.apply_user_paths(up)
    edge = importlib.import_module("lindoma.tts.edge_engine")
    scanner = importlib.import_module("lindoma.hardware.scanner")
    assert edge._edge_cache_dir() == tmp_path / "cache"
    assert scanner.calibration_path() == tmp_path / "config" / "calibration.json"
    # engine without override takes the directory from current(), not import-time
    assert edge.EdgeTTSEngine()._cache_root() == tmp_path / "cache"


def test_import_creates_no_dirs(tmp_path, monkeypatch):
    from pathlib import Path as _P

    monkeypatch.setattr(_P, "home", lambda: tmp_path)
    for name in ("lindoma.tts.edge_engine", "lindoma.hardware.scanner"):
        importlib.import_module(name)
    assert not (tmp_path / "cache").exists()
    assert not (tmp_path / "edge_cache").exists()
    assert not (tmp_path / ".config").exists()


def test_import_creates_no_engine_instances(monkeypatch):
    edge = importlib.import_module("lindoma.tts.edge_engine")
    calls = {"n": 0}
    orig = edge.EdgeTTSEngine.__init__

    def counting(self, *a, **k):
        calls["n"] += 1
        orig(self, *a, **k)

    monkeypatch.setattr(edge.EdgeTTSEngine, "__init__", counting)
    assert calls["n"] == 0


def test_session_starts_without_the_network_libraries() -> None:
    code = (
        "import sys, lindoma.core.runtime; print([m for m in ('aiohttp', 'edge_tts') "
        "if m in sys.modules])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "[]"


def test_cli_applies_paths_before_server(monkeypatch):
    from lindoma import cli

    order = []
    monkeypatch.setattr(cli, "apply_user_paths", lambda up: order.append("apply"))
    monkeypatch.setattr(cli, "launch_server", lambda p, h, po, up=None: order.append("server"))
    monkeypatch.setattr("sys.argv", ["lindoma", "--headless", "--port", "0"])
    cli.main()
    assert order == ["apply", "server"]
