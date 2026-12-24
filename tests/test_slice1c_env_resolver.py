"""Slice 1C regression: Twitch .env resolver (core/env.resolve_twitch_env)."""

from __future__ import annotations

from pathlib import Path

import os

import pytest

from lindoma.core.env import resolve_twitch_env
from lindoma.user_paths import UserDataPaths, apply_user_paths


@pytest.fixture(autouse=True)
def _file_env(monkeypatch):
    """These tests cover the plaintext .env contract; Windows vault is separate."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as cs

        monkeypatch.setattr(cs, "using_windows", lambda: False)


K1 = "LINDOMA_TWITCH_CLIENT_ID"
K2 = "LINDOMA_TWITCH_TOKEN"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    import lindoma.core.env as ce

    monkeypatch.setattr(ce, "_repo_root", lambda: repo)
    return home, repo


def _w(p: Path, text: str) -> Path:
    p.write_text(text, encoding="utf-8")
    return p


def test_primary_when_new_has_both_keys(env):
    home, repo = env
    new = _w(home / ".env", f"{K1}=cid\n{K2}=tok\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.source == "primary"
    assert r.path == new
    assert r.client_id == "cid" and r.token == "tok"
    assert r.missing_keys == ()
    assert r.env == {K1: "cid", K2: "tok"}


def test_legacy_when_new_is_empty_and_old_has_both(env):
    home, repo = env
    _w(home / ".env", "# empty\n")
    old = _w(repo / ".env", f"{K1}=cid\n{K2}=tok\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.source == "legacy"
    assert r.path == old
    assert r.client_id == "cid" and r.token == "tok"


def test_incomplete_when_new_has_one_key_no_fallback_no_merge(env):
    home, repo = env
    new = _w(home / ".env", f"{K1}=cid\n")
    _w(repo / ".env", f"{K1}=oldcid\n{K2}=oldtok\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.source == "incomplete"
    assert r.path == new
    assert r.client_id == "cid" and r.token is None
    assert r.missing_keys == (K2,)
    assert r.env == {K1: "cid"}  # старый НЕ подмешан


def test_missing_when_neither_has_keys(env):
    home, repo = env
    _w(home / ".env", "# x\n")
    _w(repo / ".env", "# y\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.source == "missing"
    assert r.path is None
    assert set(r.missing_keys) == {K1, K2}


def test_empty_value_counts_as_missing(env):
    home, repo = env
    _w(home / ".env", f"{K1}=cid\n{K2}=   \n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.source == "incomplete"
    assert r.missing_keys == (K2,)


def test_portable_primary(env, tmp_path):
    home, repo = env
    root = tmp_path / "port"
    root.mkdir()
    _w(root / ".env", f"{K1}=cid\n{K2}=tok\n")
    apply_user_paths(UserDataPaths(root=root, portable=True))
    r = resolve_twitch_env()
    assert r.source == "primary" and r.path == root / ".env"


def test_portable_no_legacy_fallback(env, tmp_path):
    home, repo = env
    _w(repo / ".env", f"{K1}=cid\n{K2}=tok\n")
    root = tmp_path / "port"
    root.mkdir()
    apply_user_paths(UserDataPaths(root=root, portable=True))
    r = resolve_twitch_env()
    assert r.source == "missing" and r.path is None


def test_portable_incomplete(env, tmp_path):
    home, repo = env
    root = tmp_path / "port"
    root.mkdir()
    _w(root / ".env", f"{K1}=cid\n")
    apply_user_paths(UserDataPaths(root=root, portable=True))
    r = resolve_twitch_env()
    assert r.source == "incomplete" and r.missing_keys == (K2,)


def test_result_carries_path_and_env_dict(env):
    home, repo = env
    new = _w(home / ".env", f"{K1}=cid\n{K2}=tok\nEXTRA=1\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.path == new
    assert r.env["EXTRA"] == "1"


def test_default_path_is_current_env_file(env):
    home, repo = env
    new = _w(home / ".env", f"{K1}=cid\n{K2}=tok\n")
    apply_user_paths(UserDataPaths())
    r = resolve_twitch_env()
    assert r.path == new == UserDataPaths().env_file
