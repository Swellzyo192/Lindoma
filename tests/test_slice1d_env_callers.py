"""Регресс среза 1D: все читатели .env через резолвер."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from lindoma.core.env import ResolveResult, load_env_file, resolve_twitch_env
from lindoma.ui.simple_mode import twitch_status_text

ROOT = Path(__file__).resolve().parents[1]
K1 = "LINDOMA_TWITCH_CLIENT_ID"
K2 = "LINDOMA_TWITCH_TOKEN"
ALLOWED = {"core/env.py", "user_paths.py", "setup_twitch.py",
           "scripts/e2e_long_run.py"}  # e2e: явный путь осознанно (треб. 5)


def test_no_independent_env_paths():
    bad = []
    pat = re.compile(r'(REPO_ROOT|_REPO_ROOT|REPO|cwd)\s*/\s*"\.env"|Path\("\.env"\)')
    for p in list((ROOT / "src").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py")):
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        if rel.endswith(tuple(ALLOWED)) or rel in ALLOWED:
            continue
        if pat.search(p.read_text(encoding="utf-8")):
            bad.append(rel)
    assert bad == []


def test_status_texts_differ():
    prim = ResolveResult("primary", None, "a", "b", (), {})
    leg = ResolveResult("legacy", None, "a", "b", (), {})
    inc = ResolveResult("incomplete", None, "a", None, (K2,), {})
    mis = ResolveResult("missing", None, None, None, (K1, K2), {})
    assert twitch_status_text(prim) == "подключено"
    assert twitch_status_text(leg) == "подключено"
    assert twitch_status_text(inc) == ".env неполный: запустите настройку Twitch"
    assert twitch_status_text(mis) == "Twitch не настроен"


def test_listeners_pair_from_resolver_file(tmp_path, monkeypatch):
    from lindoma.chat import listeners as L
    f = tmp_path / ".env"
    f.write_text(f"{K1}=cidA\n{K2}=tokA\n", encoding="utf-8")
    res = ResolveResult("primary", f, "cidA", "tokA", (), {})
    monkeypatch.setattr(L, "resolve_twitch_env", lambda path=None: res,
                        raising=False)
    import lindoma.core.env as ce
    monkeypatch.setattr(ce, "resolve_twitch_env", lambda path=None: res)
    ln = L.TwitchListener.__new__(L.TwitchListener)
    ln._client_id = None
    ln._token = None
    cid, tok = ln._resolve_credentials()
    assert (cid, tok) == ("cidA", "tokA")


def test_non_twitch_vars_reach_environ(tmp_path):
    f = tmp_path / "x.env"
    f.write_text("EXTRA1D=1\n", encoding="utf-8")
    load_env_file(f)
    assert sys.modules["os"].environ["EXTRA1D"] == "1"


def test_stale_twitch_keys_removed_on_source_switch(tmp_path):
    a = tmp_path / "a.env"
    a.write_text(f"{K1}=cida\n{K2}=toka\n", encoding="utf-8")
    b = tmp_path / "b.env"
    b.write_text("OTHER=1\n", encoding="utf-8")
    load_env_file(a)
    load_env_file(b)
    import os
    assert K2 not in os.environ


def test_missing_leaves_no_twitch_keys(tmp_path, monkeypatch):
    import os
    import lindoma.core.env as ce
    monkeypatch.setattr(ce, "resolve_twitch_env",
                        lambda path=None: ResolveResult("missing", None, None, None, (K1, K2), {}))
    load_env_file()
    assert K1 not in os.environ and K2 not in os.environ


def test_imports_do_not_read_env(tmp_path):
    import os
    home = tmp_path / "home"
    home.mkdir()
    (home / ".env").write_text(f"{K1}=cid\n{K2}=tok\n", encoding="utf-8")
    code = ("import os, lindoma.ui.simple_mode, lindoma.chat.listeners, "
            "lindoma.core.runtime; print('LINDOMA_TWITCH_TOKEN' in os.environ)")
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path,
                         capture_output=True, text=True,
                         env={**os.environ, "HOME": str(home),
                              "USERPROFILE": str(home)})
    assert out.stdout.strip() == "False"