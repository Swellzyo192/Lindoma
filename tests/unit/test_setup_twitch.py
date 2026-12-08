"""Offline tests for scripts/setup_twitch.py (no network, no twitchio)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "setup_twitch.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("setup_twitch_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["setup_twitch_under_test"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def mod():
    return _load_module()


# --- resolve_client_id -------------------------------------------------


def test_cli_value_wins(mod, monkeypatch):
    monkeypatch.setenv(mod.vt_key("CLIENT_ID"), "from_env")
    assert mod.resolve_client_id("from_cli") == "from_cli"


def test_env_value_used(mod, monkeypatch):
    monkeypatch.delenv(mod.vt_key("CLIENT_ID"), raising=False)
    monkeypatch.setenv(mod.vt_key("CLIENT_ID"), "env_id_123")
    assert mod.resolve_client_id(None) == "env_id_123"
    assert mod.resolve_client_id("") == "env_id_123"


def test_interactive_prompt(mod, monkeypatch):
    monkeypatch.delenv(mod.vt_key("CLIENT_ID"), raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": " prompted_id ")
    assert mod.resolve_client_id(None) == "prompted_id"


def test_non_tty_without_id_exits(mod, monkeypatch):
    monkeypatch.delenv(mod.vt_key("CLIENT_ID"), raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        mod.resolve_client_id(None)


def test_empty_prompt_exits(mod, monkeypatch):
    monkeypatch.delenv(mod.vt_key("CLIENT_ID"), raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "   ")
    with pytest.raises(SystemExit):
        mod.resolve_client_id(None)


# --- merge_env_text ----------------------------------------------------


def test_merge_creates_missing_keys(mod):
    cid_key, tok_key = mod.vt_key("CLIENT_ID"), mod.vt_key("TOKEN")
    text, replaced, kept = mod.merge_env_text(
        "", {cid_key: "cid", tok_key: "tok"}, confirm=lambda k, o: True
    )
    assert f"{cid_key}=cid" in text
    assert f"{tok_key}=tok" in text
    assert text.endswith("\n")
    assert len(replaced) == 2
    assert kept == []


def test_merge_preserves_comments_and_other_keys(mod):
    cid_key = mod.vt_key("CLIENT_ID")
    existing = "# comment\nOTHER=keepme\n"
    text, _, _ = mod.merge_env_text(
        existing, {cid_key: "cid"}, confirm=lambda k, o: True
    )
    assert "# comment" in text
    assert "OTHER=keepme" in text
    assert f"{cid_key}=cid" in text


def test_merge_keeps_existing_when_confirm_false(mod):
    key = mod.vt_key("TOKEN")
    existing = f"{key}=old_value\n"
    text, replaced, kept = mod.merge_env_text(
        existing, {key: "new_value"}, confirm=lambda k, o: False
    )
    assert f"{key}=old_value" in text
    assert "new_value" not in text
    assert kept == [key]
    assert replaced == []


def test_merge_replaces_when_confirm_true(mod):
    key = mod.vt_key("TOKEN")
    new_val = "fresh" + "_value"
    existing = f"{key}=old_value\n"
    text, replaced, kept = mod.merge_env_text(
        existing, {key: new_val}, confirm=lambda k, o: True
    )
    assert f"{key}={new_val}" in text
    assert replaced == [key]
    assert kept == []


def test_merge_empty_existing_value_replaced_without_confirm(mod):
    key = mod.vt_key("CLIENT_ID")
    existing = f"{key}=\n"
    calls = []

    def confirm(k, o):
        calls.append(k)
        return False

    text, _, _ = mod.merge_env_text(existing, {key: "cid"}, confirm=confirm)
    assert f"{key}=cid" in text
    assert calls == []  # пустое старое значение не требует вопроса


def test_merge_identical_value_no_confirm(mod):
    key = mod.vt_key("CLIENT_ID")
    existing = f"{key}=same\n"

    def confirm(k, o):
        raise AssertionError("must not ask when value is identical")

    text, replaced, kept = mod.merge_env_text(existing, {key: "same"}, confirm=confirm)
    assert replaced == [key]
    assert kept == []


def test_scopes_constant(mod):
    assert mod.SCOPES == ["user:read:chat"]