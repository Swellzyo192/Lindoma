"""Offline release checks for long-running chat sessions and shared profiles."""

import asyncio
import multiprocessing
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from lindoma import user_paths
from lindoma.chat.listeners import TwitchListener, YouTubeListener
from lindoma.core import twitch_auth


def _credentials(path, token="initial", refresh="initial-refresh", expires=1):
    path.write_text(
        f"LINDOMA_TWITCH_CLIENT_ID=app\nLINDOMA_TWITCH_TOKEN={token}\n"
        f"LINDOMA_TWITCH_REFRESH_TOKEN={refresh}\nLINDOMA_TWITCH_EXPIRES_AT={expires}\n",
        encoding="utf-8",
    )


def _client(monkeypatch, response):
    import twitchio

    client = MagicMock()
    client.listen.side_effect = lambda: lambda fn: fn
    client.login = AsyncMock()
    client.close = AsyncMock()
    client.fetch_users = AsyncMock(return_value=[SimpleNamespace(id="channel")])
    client.subscribe_websocket = AsyncMock(return_value=response)
    monkeypatch.setattr(twitchio, "Client", lambda **kwargs: client)
    return client


def _validation(monkeypatch, results):
    from twitchio.authentication.oauth import OAuth

    check = AsyncMock(side_effect=results)
    monkeypatch.setattr(OAuth, "validate_token", check)
    return check


def _payload(**changes):
    values = {"user_id": "viewer", "client_id": "app", "scopes": ["user:read:chat"]}
    return SimpleNamespace(**(values | changes))


class Rejected(Exception):
    status = 401


@pytest.mark.asyncio
async def test_twitch_rotates_after_hourly_rejection_and_resubscribes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    profile = user_paths.UserDataPaths(tmp_path, portable=True)
    monkeypatch.setattr(user_paths, "_CURRENT", profile)
    if os.name == "nt":
        # Never use the real Windows vault during a test run.
        store = twitch_auth.credential_store
        values = {
            store.CLIENT_KEY: "app",  # pragma: allowlist secret
            store.ACCESS_KEY: "initial",  # pragma: allowlist secret (dummy in-memory test credentials)
            store.REFRESH_KEY: "initial-refresh",
            store.EXPIRES_KEY: "9999999999",
        }
        monkeypatch.setattr(store, "read_windows", lambda _: values.copy())
        monkeypatch.setattr(store, "write_windows", lambda _, new: values.update(new))
    else:
        _credentials(profile.env_file, expires=9999999999)
    client = _client(monkeypatch, {"data": [{"id": "sub"}]})
    check = _validation(monkeypatch, [_payload(), Rejected(), _payload()])
    calls = []

    def post(body: dict[str, str]) -> dict[str, object]:
        calls.append(body["grant_type"])
        return dict(access_token="renewed", refresh_token="replacement", expires_in=3600)

    monkeypatch.setattr(twitch_auth, "request_token", post)
    listener = TwitchListener()
    listener.VALIDATE_INTERVAL = 0.01
    await listener.connect("channel")
    await asyncio.wait_for(listener.wait_disconnected(), 2)
    assert not listener.connected and listener.fatal_disconnect_reason is None
    assert calls == ["refresh_token"]
    client.close.assert_awaited_once()
    listener.VALIDATE_INTERVAL = 3600
    await listener.connect("channel")
    try:
        assert listener.connected and client.subscribe_websocket.await_count == 2
        assert [c.args for c in check.await_args_list] == [("initial",), ("initial",), ("renewed",)]
        pending = listener._validation_task
    finally:
        await listener.disconnect()
    assert pending.done() and listener._validation_task is None


@pytest.mark.asyncio
@pytest.mark.parametrize("tick", [Rejected(), _payload(scopes=[]), _payload(user_id="other")])
async def test_twitch_periodic_revocation_ends_manual_session(monkeypatch, tick):
    client = _client(monkeypatch, {"data": [{"id": "sub"}]})
    _validation(monkeypatch, [_payload(), tick])
    listener = TwitchListener("app", "manual")
    listener.VALIDATE_INTERVAL = 0.005
    await listener.connect("channel")
    await asyncio.wait_for(listener.wait_disconnected(), 1)
    assert not listener.connected and listener.fatal_disconnect_reason
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_twitch_conflict_does_not_report_connected(monkeypatch):
    client = _client(monkeypatch, None)
    _validation(monkeypatch, [_payload()])
    listener = TwitchListener("app", "manual")
    with pytest.raises(RuntimeError, match="Подписка"):
        await listener.connect("channel")
    assert not listener.connected and listener._validation_task is None
    client.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [True, False])
async def test_real_pytchat_transport_error_uses_bounded_reconnect(monkeypatch, held):
    import pytchat
    from pytchat.core.pytchat import PytchatCore

    # Keep real pytchat.get(), processor and status machinery. No live endpoint.
    monkeypatch.setattr(PytchatCore, "_setup", lambda self: setattr(self, "continuation", "test"))

    def interrupted(req):
        raise httpx.RemoteProtocolError("disconnected")

    with httpx.Client(transport=httpx.MockTransport(interrupted)) as client:
        original = pytchat.create

        def create(target, **kw):
            assert not kw["hold_exception"]
            return original(target, client=client, **(kw | {"hold_exception": held}))

        monkeypatch.setattr(pytchat, "create", create)
        listener = YouTubeListener()
        for attempt in range(1, 4):
            await listener.connect("abcdefghijk")
            await asyncio.wait_for(listener.wait_disconnected(), 1)
            assert listener._poll_failures == attempt
            assert bool(listener.fatal_disconnect_reason) is (attempt == 3)
        await listener.disconnect()


def test_youtube_obeys_poll_interval_and_idle_stop():
    listener = YouTubeListener()
    chat = MagicMock()
    chat.is_alive.return_value = True
    chat.get.return_value = SimpleNamespace(items=[], interval=3.25)
    listener._chat = chat
    waits = []

    def wait(seconds):
        waits.append(seconds)
        listener._stop.set()

    listener._stop.wait = wait
    listener._pump()
    assert waits == [3.25] and not listener.fatal_disconnect_reason


def _refresh_worker(path, barrier, queue):
    def post(body):
        # Record actual rotations, not merely the number of callers.
        with path.with_name("rotations").open("a") as out:
            out.write("rotate\n")
        time.sleep(0.15)
        return dict(access_token="new", refresh_token="new-refresh", expires_in=3600)

    barrier.wait(timeout=10)
    r = twitch_auth.get_valid_token(path, post=post, rejected_token="initial")
    queue.put((r.ok, r.token))


@pytest.mark.skipif(os.name == "nt", reason="POSIX profile; native Windows uses credential vault")
def test_separate_processes_rotate_once(tmp_path):
    path = tmp_path / ".env"
    _credentials(path)
    ctx = multiprocessing.get_context("spawn")
    barrier, queue = ctx.Barrier(2), ctx.Queue()
    ps = [ctx.Process(target=_refresh_worker, args=(path, barrier, queue)) for _ in range(2)]
    try:
        for proc in ps:
            proc.start()
        for proc in ps:
            proc.join(12)
        assert [p.exitcode for p in ps] == [0, 0]
        assert [queue.get(timeout=1) for _ in ps] == [(True, "new")] * 2
        assert path.with_name("rotations").read_text().splitlines() == ["rotate"]
    finally:
        for proc in ps:
            if proc.is_alive():
                proc.terminate()
                proc.join()


@pytest.mark.skipif(os.name == "nt", reason="POSIX profile")
def test_refresh_rejection_rereads_external_rotation(tmp_path):
    path = tmp_path / ".env"
    _credentials(path)

    def post(body):
        _credentials(path, "new", "new-refresh", expires=9999999999)
        raise twitch_auth.RefreshRejected()

    result = twitch_auth.get_valid_token(path, post=post, rejected_token="initial")
    assert result.ok and result.token == "new"


def test_youtube_internal_retry_exhaustion_not_a_finished_stream():
    from pytchat.exceptions import RetryExceedMaxCount

    listener = YouTubeListener()
    chat = MagicMock()
    chat.is_alive.return_value = True
    chat.get.side_effect = RetryExceedMaxCount()
    listener._chat = chat
    for attempt in range(1, 4):
        listener._pump()
        assert listener._poll_failures == attempt
        assert bool(listener.fatal_disconnect_reason) is (attempt == 3)


def test_periodic_validation_checks_short_lived_grants_before_the_hour():
    listener = TwitchListener()
    assert listener._validation_delay(_payload(expires_in=30)) == 31
    assert 0 < listener._validation_delay(_payload(expires_in=86400)) < 3600
