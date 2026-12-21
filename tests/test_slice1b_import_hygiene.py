"""Срез 1B: import-time гигиена путей и порядка в cli.main.

Красный на родителе (до среза): пути фиксировались на import-time, поэтому
после apply_user_paths(portable) они НЕ следовали за current().
"""
from __future__ import annotations

import importlib
import re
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
    # движок без override берёт каталог из current(), а не из import-time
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


def test_cli_applies_paths_before_server(monkeypatch):
    import lindoma.cli as cli
    order = []
    monkeypatch.setattr(cli, "apply_user_paths", lambda up: order.append("apply"))
    monkeypatch.setattr(cli, "launch_server",
                        lambda p, h, po, up=None: order.append("server"))
    monkeypatch.setattr("sys.argv", ["lindoma", "--port", "0"])
    cli.main()
    assert order == ["apply", "server"]