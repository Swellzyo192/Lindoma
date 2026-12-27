"""Offline regression tests at the actual Twitch listener/setup entry points."""

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from lindoma import user_paths
from lindoma.chat.listeners import TwitchListener
from lindoma.core import setup_twitch, twitch_auth


@pytest.fixture(autouse=True)
def _file_env(monkeypatch):
    """These tests cover the plaintext .env contract; Windows vault is separate."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as cs

        monkeypatch.setattr(cs, "using_windows", lambda: False)


CID = "app-test"
OLD = "old-test"
ROTATED = "rotated-test"


@pytest.fixture
def profile(tmp_path, monkeypatch):
    root = user_paths.UserDataPaths(tmp_path, portable=True)
    monkeypatch.setattr(user_paths, "_CURRENT", root)
    return root.env_file


def save_profile(path, expiry):
    path.write_text(
        f"LINDOMA_TWITCH_CLIENT_ID={CID}\nLINDOMA_TWITCH_TOKEN={OLD}\n"
        f"LINDOMA_TWITCH_REFRESH_TOKEN={OLD}\nLINDOMA_TWITCH_EXPIRES_AT={expiry}\n"
        "UNRELATED=keep\n",
        encoding="utf-8",
    )


def _seed_vault(profile):
    """On Windows the resolver reads the vault, not the plaintext file."""
    if os.name == "nt":
        from lindoma.core import twitch_credentials as _cs

        vals = dict(
            l.split("=", 1) for l in profile.read_text(encoding="utf-8").splitlines() if "=" in l
        )
        _cs.write_windows(profile, vals)


@pytest.mark.asyncio
@pytest.mark.parametrize("expiry", [1, 9999999999])
async def test_listener_refreshes_on_expiry_or_one_401(profile, monkeypatch, expiry):
    """No refresh transport passed to connect: exercise the production wiring."""
    save_profile(profile, expiry)
    _seed_vault(profile)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"access_token": ROTATED, "refresh_token": ROTATED, "expires_in": 3600},
        )

    class Rejected(Exception):
        status = 401

    listener = TwitchListener()
    connection = AsyncMock(side_effect=[Rejected(), None] if expiry != 1 else [None])
    monkeypatch.setattr(listener, "_connect_once", connection)
    monkeypatch.setattr(twitch_auth.httpx, "post", post)
    await listener.connect("channel")
    seen = [c.args[2] for c in connection.await_args_list]
    assert seen == ([ROTATED] if expiry == 1 else [OLD, ROTATED])
    assert len(calls) == 1 and calls[0][0] == twitch_auth.TOKEN_URL
    assert calls[0][1]["data"]["grant_type"] == "refresh_token"
    assert calls[0][1]["data"]["refresh_token"] == OLD
    text = profile.read_text(encoding="utf-8")
    assert ROTATED in text and "UNRELATED=keep" in text
    if __import__("os").name != "nt":
        assert stat.S_IMODE(profile.stat().st_mode) == 0o600


@pytest.mark.asyncio
@pytest.mark.parametrize("status,expected", [(401, RuntimeError), (503, ConnectionError)])
async def test_refresh_rejection_is_not_a_network_outage(profile, monkeypatch, status, expected):
    save_profile(profile, 1)
    _seed_vault(profile)
    original = profile.read_bytes()

    def post(url, **kwargs):
        import httpx

        return httpx.Response(status, request=httpx.Request("POST", url))

    monkeypatch.setattr(twitch_auth.httpx, "post", post)
    with pytest.raises(expected):
        await TwitchListener().connect("channel")
    assert profile.read_bytes() == original
    assert not list(profile.parent.glob(".env.lindoma-*"))


def test_env_only_manual_pair_survives_load(profile, monkeypatch):
    from lindoma.core.env import load_env_file

    monkeypatch.setenv("LINDOMA_TWITCH_CLIENT_ID", CID)
    monkeypatch.setenv("LINDOMA_TWITCH_TOKEN", OLD)
    load_env_file()
    assert TwitchListener()._resolve_credentials() == (CID, OLD)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "validation_error", "write_error"])
async def test_setup_only_reports_success_after_validated_commit(tmp_path, monkeypatch, outcome):
    from lindoma.core import setup_twitch as mod

    path = tmp_path / ".env"
    save_profile(path, 1)
    original = path.read_bytes()
    events = []

    class OAuth:
        def __init__(self, **kwargs):
            pass

        async def device_code_flow(self):
            return {"device_code": "stub", "user_code": "S-T-U-B"}

        async def device_code_authorization(self, **kwargs):
            return {"access_token": ROTATED, "refresh_token": ROTATED, "expires_in": 3600}

        async def validate_token(self, value):
            assert path.read_bytes() == original
            if outcome == "validation_error":
                raise ValueError("unavailable")
            return SimpleNamespace(
                user_id="stub", login="reader", client_id=CID, scopes=["user:read:chat"]
            )

        async def close(self):
            pass

    monkeypatch.setattr("twitchio.authentication.oauth.OAuth", OAuth)
    if outcome == "write_error":

        def fail(*args, **kwargs):
            raise OSError("permission")

        monkeypatch.setattr(mod, "write_env_atomic", fail)
    monkeypatch.setattr(
        mod, "gui_emit", lambda kind, **fields: events.append((kind, path.read_bytes()))
    )
    rc = await mod.run_setup(CID, env_path=path, gui=True)
    if outcome == "success":
        assert rc == 0 and events[-1][0] == "success"
        assert ROTATED.encode() in events[-1][1]
    else:
        assert rc == 1 and not any(kind == "success" for kind, _ in events)
        assert path.read_bytes() == original


@pytest.mark.asyncio
async def test_code_that_twitch_has_ended_is_reported_as_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from twitchio import DeviceCodeFlowException, DeviceCodeRejection, HTTPException

    rejection = DeviceCodeFlowException(
        original=HTTPException("", status=400, extra={"message": "invalid device code"}),
        reason=DeviceCodeRejection.INVALID_DEVICE_CODE,
    )
    code = {"device_code": "stub", "user_code": "STUB", "expires_in": 900}
    oauth = AsyncMock()
    oauth.device_code_flow.return_value = code
    oauth.device_code_authorization.side_effect = rejection
    monkeypatch.setattr("twitchio.authentication.oauth.OAuth", Mock(return_value=oauth))
    assert await setup_twitch.run_setup(CID, env_path=tmp_path / ".env", gui=True) == 1
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events[0]["expires_in"] == 900
    assert events[-1]["code"] == "expired"


def test_two_rejected_connections_share_the_rotated_token(profile, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    save_profile(profile, 9999999999)
    _seed_vault(profile)
    calls = []

    def post(body):
        calls.append(body)
        return {"access_token": ROTATED, "refresh_token": ROTATED, "expires_in": 3600}

    def refresh(_):
        return twitch_auth.get_valid_token(profile, post=post, rejected_token=OLD)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(refresh, range(2)))
    assert all(result.token == ROTATED for result in results)
    assert len(calls) == 1
