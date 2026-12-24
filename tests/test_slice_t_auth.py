"""Twitch token lifecycle regressions (STEP T): refresh, rotation, reauth,
one attempt per call.
"""

import logging
import os

import pytest

from lindoma.core.twitch_auth import get_valid_token


@pytest.fixture(autouse=True)
def _file_env(monkeypatch):
    """These tests cover the plaintext .env contract; Windows vault is separate."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as cs

        monkeypatch.setattr(cs, "using_windows", lambda: False)


OLD_TOKEN = "tok_old"
OLD_REFRESH = "ref_old"
NEW_TOKEN = "tok_new"
NEW_REFRESH = "ref_new"
CLIENT = "cid"


def _env(path, expires="1000"):
    path.write_text(
        f"LINDOMA_TWITCH_CLIENT_ID={CLIENT}\n"
        f"LINDOMA_TWITCH_TOKEN={OLD_TOKEN}\n"
        f"LINDOMA_TWITCH_REFRESH_TOKEN={OLD_REFRESH}\n"
        f"LINDOMA_TWITCH_EXPIRES_AT={expires}\n"
        "FOO=bar\n",
        encoding="utf-8",
    )


def _post_ok(payload):
    def post(body):
        assert body["grant_type"] == "refresh_token"
        assert body["refresh_token"] == OLD_REFRESH
        return payload

    return post


def test_refresh_success_merge(tmp_path):
    p = tmp_path / ".env"
    _env(p)
    res = get_valid_token(
        p,
        post=_post_ok(
            {"access_token": NEW_TOKEN, "refresh_token": NEW_REFRESH, "expires_in": 3600}
        ),
        now=lambda: 2000.0,
    )
    assert res.ok and res.token == NEW_TOKEN
    txt = p.read_text(encoding="utf-8")
    assert f"LINDOMA_TWITCH_TOKEN={NEW_TOKEN}" in txt
    assert "FOO=bar" in txt


def test_rotation_keeps_new_refresh(tmp_path):
    p = tmp_path / ".env"
    _env(p)
    get_valid_token(
        p,
        post=_post_ok({"access_token": NEW_TOKEN, "refresh_token": NEW_REFRESH, "expires_in": 10}),
        now=lambda: 2000.0,
    )
    txt = p.read_text(encoding="utf-8")
    assert f"LINDOMA_TWITCH_REFRESH_TOKEN={NEW_REFRESH}" in txt
    assert OLD_REFRESH not in txt


def test_transport_failure_env_untouched(tmp_path):
    p = tmp_path / ".env"
    _env(p)
    before = p.read_bytes()

    def boom(body):
        raise RuntimeError("net down")

    res = get_valid_token(p, post=boom, now=lambda: 2000.0)
    assert not res.ok and res.status == "temporary"
    assert p.read_bytes() == before


def test_exactly_one_refresh_attempt(tmp_path):
    p = tmp_path / ".env"
    _env(p)
    calls = []

    def post(body):
        calls.append(1)
        return {"access_token": NEW_TOKEN, "refresh_token": NEW_REFRESH, "expires_in": 10}

    get_valid_token(p, post=post, now=lambda: 2000.0)
    assert len(calls) == 1


def test_valid_token_no_refresh(tmp_path):
    p = tmp_path / ".env"
    _env(p, expires="9999999999")
    calls = []
    res = get_valid_token(p, post=lambda b: calls.append(1), now=lambda: 1000.0)
    assert res.ok and res.token == OLD_TOKEN and not calls


def test_tokens_absent_in_logs(tmp_path, caplog):
    p = tmp_path / ".env"
    _env(p)
    with caplog.at_level(logging.DEBUG):
        get_valid_token(
            p,
            post=_post_ok(
                {"access_token": NEW_TOKEN, "refresh_token": NEW_REFRESH, "expires_in": 10}
            ),
            now=lambda: 2000.0,
        )
    blob = caplog.text
    assert OLD_TOKEN not in blob and NEW_TOKEN not in blob
    assert OLD_REFRESH not in blob and NEW_REFRESH not in blob
