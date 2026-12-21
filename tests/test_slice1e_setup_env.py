"""Slice 1E: setup_twitch --env-file, merge write, atomicity, bat, QProcess.

Tests write to a tmp dir."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _file_env(monkeypatch):
    """These tests cover the plaintext .env contract; Windows vault is separate."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as cs
        monkeypatch.setattr(cs, "using_windows", lambda: False)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_env_file_arg_writes_there_and_resolver_reads_it(tmp_path, monkeypatch):
    import lindoma.user_paths as up
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(up, "current", lambda: up.UserDataPaths(portable=True, root=root))
    st = _load("st1e", "scripts/setup_twitch.py")
    target = root / ".env"
    (target).write_text("FOO=bar\n", encoding="utf-8")
    from lindoma.core.env import ResolveResult
    import lindoma.core.env as ce
    # emulate a successful device-flow: write through the same write function
    st.write_env_atomic(
        target, "FOO=bar\n",
        {"LINDOMA_TWITCH_CLIENT_ID": "cid", "LINDOMA_TWITCH_TOKEN": "tok"},
        confirm=lambda k, o: True,
    )
    text = target.read_text(encoding="utf-8")
    assert "FOO=bar" in text  # merge: посторонние ключи сохранены
    assert "LINDOMA_TWITCH_TOKEN=tok" in text
    res = ce.resolve_twitch_env()  # portable: тот же файл
    assert res.source == "primary" and res.token == "tok"


def test_merge_keeps_others_updates_twitch(tmp_path):
    st = _load("st1e2", "scripts/setup_twitch.py")
    p = tmp_path / ".env"
    p.write_text("KEEP=1\nLINDOMA_TWITCH_TOKEN=old\n", encoding="utf-8")
    st.write_env_atomic(p, p.read_text(encoding="utf-8"),
                        {"LINDOMA_TWITCH_TOKEN": "new"},
                        confirm=lambda k, o: True)
    t = p.read_text(encoding="utf-8")
    assert "KEEP=1" in t and "LINDOMA_TWITCH_TOKEN=new" in t
    assert "old" not in t


def test_write_error_leaves_original_and_no_part(tmp_path, monkeypatch):
    st = _load("st1e3", "scripts/setup_twitch.py")
    p = tmp_path / ".env"
    p.write_bytes(b"ORIGINAL\n")
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        st.write_env_atomic(p, "ORIGINAL\n", {"K": "v"}, confirm=lambda k, o: True)
    assert p.read_bytes() == b"ORIGINAL\n"
    assert not list(tmp_path.glob("*.part"))


def test_default_path_is_resolver(tmp_path, monkeypatch):
    import lindoma.user_paths as up
    root = tmp_path / "r2"
    monkeypatch.setattr(up, "current", lambda: up.UserDataPaths(portable=True, root=root))
    st = _load("st1e4", "scripts/setup_twitch.py")
    assert st.default_env_path() == up.current().env_file


def test_bat_passes_args(build_dir_tmp):
    bp = _load("bp1e", "build_portable.py")
    monkeypatch_dir = build_dir_tmp
    bp.BUILD_DIR = monkeypatch_dir
    bp.create_setup_twitch_launcher()
    bat = (monkeypatch_dir / "setup_twitch.bat").read_text(encoding="utf-8")
    assert "setup_twitch.py" in bat
    assert "%*" in bat  # аргументы пробрасываются


@pytest.fixture
def build_dir_tmp(tmp_path):
    return tmp_path


def test_guard_lowercase_key_env_file_rejected_by_name():
    cs = _load("cs1e", "scripts/check_staged.py")
    assert cs.SECRET_RE.search("token=synthetic") is not None
    assert cs.SECRET_RE.search("TOKEN=synthetic") is not None
