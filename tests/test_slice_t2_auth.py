"""Regressions of the refresh lock and the legacy branch.

One HTTP call for two threads; a token without refresh.
"""

import os
import threading
import time

import pytest

from lindoma.core.twitch_auth import get_valid_token


@pytest.fixture(autouse=True)
def _file_env(monkeypatch):
    """These tests cover the plaintext .env contract; Windows vault is separate."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as cs

        monkeypatch.setattr(cs, "using_windows", lambda: False)


NEW_TOKEN = "tok_new"
NEW_REFRESH = "ref_new"


def _env_expired(path):
    path.write_text(
        "LINDOMA_TWITCH_CLIENT_ID=cid\n"
        "LINDOMA_TWITCH_TOKEN=tok_old\n"
        "LINDOMA_TWITCH_REFRESH_TOKEN=ref_old\n"
        "LINDOMA_TWITCH_EXPIRES_AT=1000\n"
        "FOO=bar\n",
        encoding="utf-8",
    )


def test_two_threads_one_http_call(tmp_path):
    p = tmp_path / ".env"
    _env_expired(p)
    calls = []

    def post(body):
        calls.append(1)
        time.sleep(0.05)
        return {"access_token": NEW_TOKEN, "refresh_token": NEW_REFRESH, "expires_in": 3600}

    results = []
    threads = [
        threading.Thread(
            target=lambda: results.append(get_valid_token(p, post=post, now=lambda: 2000.0))
        )
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert all(r.ok and r.token == NEW_TOKEN for r in results)
    txt = p.read_text(encoding="utf-8")
    assert txt.count(f"LINDOMA_TWITCH_TOKEN={NEW_TOKEN}") == 1
    assert txt.count(f"LINDOMA_TWITCH_REFRESH_TOKEN={NEW_REFRESH}") == 1
    assert "FOO=bar" in txt


def test_legacy_token_only_401_reauth_no_http(tmp_path):
    p = tmp_path / ".env"
    p.write_text("LINDOMA_TWITCH_CLIENT_ID=cid\nLINDOMA_TWITCH_TOKEN=tok_old\n", encoding="utf-8")
    before = p.read_bytes()
    calls = []
    res = get_valid_token(
        p, post=lambda b: calls.append(1), validate=lambda t: False, now=lambda: 2000.0
    )
    assert not res.ok and res.status == "reauth_required"
    assert calls == []
    assert p.read_bytes() == before
