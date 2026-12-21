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
    monkeypatch.setenv("LINDOMA_USER_DATA", str(tmp_path / "home"))
    for name in ("lindoma.tts.edge_engine", "lindoma.hardware.scanner"):
        importlib.import_module(name)
    assert not (tmp_path / "home").exists() or not any(
        (tmp_path / "home").rglob("edge_voices.json"))


def test_import_creates_no_engine_instances(monkeypatch):
    edge = importlib.import_module("lindoma.tts.edge_engine")
    calls = {"n": 0}
    orig = edge.EdgeTTSEngine.__init__

    def counting(self, *a, **k):
        calls["n"] += 1
        orig(self, *a, **k)

    monkeypatch.setattr(edge.EdgeTTSEngine, "__init__", counting)
    importlib.reload(edge)
    assert calls["n"] == 0


def test_cli_applies_paths_before_engine_creation():
    src = (ROOT / "src" / "lindoma" / "cli.py").read_text(encoding="utf-8")
    apply_at = src.index("apply_user_paths(")
    engine_at = re.search(r"\w+Engine\(|create_engine\(", src)
    assert engine_at is None or engine_at.start() > apply_at