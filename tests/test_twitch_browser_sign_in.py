"""Browser sign-in, sign-out and verification with synthetic accounts and no network."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import socket
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from lindoma import user_paths
from lindoma.core import env, setup_twitch, twitch_auth, twitch_pkce
from lindoma.core import twitch_credentials as store
from lindoma.core.twitch_auth import SignInError, SignInFailure

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CALLBACK = urlsplit(twitch_pkce.REDIRECT_URI)
HOST = CALLBACK.netloc
TOKENS: dict[str, object] = {
    "access_token": "new-access",
    "refresh_token": "new-refresh",
    "expires_in": 3600,
}


def call(query: dict[str, str], *, host: str = HOST, path: str = CALLBACK.path) -> int:
    """Send one request the way a browser on this computer would."""
    connection = http.client.HTTPConnection("127.0.0.1", CALLBACK.port, timeout=5)
    connection.request("GET", f"{path}?{urlencode(query)}", headers={"Host": host})
    status = connection.getresponse().status
    connection.close()
    return status


def state_of(url: str) -> str:
    return parse_qs(urlsplit(url).query)["state"][0]


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    sent: list[dict[str, str]] = []

    def request_token(body: dict[str, str]) -> dict[str, object]:
        sent.append(body)
        return TOKENS

    monkeypatch.setattr(twitch_pkce, "request_token", request_token)
    return sent


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(store, "using_windows", lambda: False)
    monkeypatch.setattr(user_paths, "_CURRENT", user_paths.UserDataPaths(tmp_path, portable=True))
    path = tmp_path / ".env"
    path.write_text(
        f"# mine\nOTHER=keep\n{store.CLIENT_KEY}=app\n{store.ACCESS_KEY}=old-access\n"
        f"{store.REFRESH_KEY}=old-refresh\n{store.EXPIRES_KEY}=9999999999\n"
        f"{store.LOGIN_KEY}=reader\n",
        encoding="utf-8",
    )
    return path


def test_only_the_expected_callback_completes_the_sign_in(requests: list[dict[str, str]]) -> None:
    opened: list[str] = []
    statuses: list[int] = []
    visits: list[threading.Thread] = []

    def browser(url: str) -> None:
        opened.append(url)
        good = {"state": state_of(url), "code": "one-code", "scope": twitch_pkce.SCOPE}

        def visit() -> None:
            statuses.extend(
                [
                    call(good | {"state": "guess"}),
                    call({"code": "one-code"}),
                    call(good, host="attacker.example"),
                    call(good, host="127.0.0.1:17843"),
                    call(good, path="/other"),
                    call(good),
                ]
            )

        visits.append(threading.Thread(target=visit, daemon=True))
        visits[0].start()

    silent: list[socket.socket] = []

    def browser_after_silence(url: str) -> None:
        silent.append(socket.create_connection(("127.0.0.1", CALLBACK.port or 0)))
        browser(url)

    with patch.object(twitch_pkce, "_wait_for_answer", wraps=twitch_pkce._wait_for_answer) as wait:
        assert twitch_pkce.sign_in("app", browser_after_silence) == TOKENS
    silent[0].close()
    visits[0].join(timeout=5)
    assert statuses == [400] * 5 + [200]
    query = parse_qs(urlsplit(opened[0]).query)
    assert opened[0].startswith(twitch_pkce.AUTHORIZE_URL + "?")
    assert query["scope"] == ["user:read:chat"]
    assert query["force_verify"] == ["true"]
    [body] = requests
    digest = hashlib.sha256(body["code_verifier"].encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    assert query["code_challenge"] == [challenge]
    assert query["code_challenge_method"] == ["S256"]
    assert body["code_verifier"] not in opened[0]
    assert body["code"] == "one-code"
    assert body["redirect_uri"] == query["redirect_uri"][0] == twitch_pkce.REDIRECT_URI
    assert "client_secret" not in body
    wait.assert_called_once()
    (listener,) = wait.call_args.args
    assert listener.socket.fileno() == -1


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        ({"error": "access_denied"}, SignInFailure.DENIED),
        ({"error": "redirect_mismatch"}, SignInFailure.REJECTED),
        ({}, SignInFailure.REJECTED),
    ],
)
def test_refusal_on_the_twitch_page(
    requests: list[dict[str, str]], answer: dict[str, str], failure: SignInFailure
) -> None:
    def browser(url: str) -> None:
        query = answer | {"state": state_of(url)}
        threading.Thread(target=call, args=(query,), daemon=True).start()

    with pytest.raises(SignInError) as error:
        twitch_pkce.sign_in("app", browser)
    assert error.value.code is failure
    assert requests == []


def test_abandoned_sign_in_expires_and_frees_the_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(twitch_pkce, "SIGN_IN_SECONDS", 0)
    for _ in range(2):
        with pytest.raises(SignInError) as error:
            twitch_pkce.sign_in("app", lambda _url: None)
        assert error.value.code is SignInFailure.EXPIRED


def test_busy_port_is_reported_before_the_browser_opens() -> None:
    def browser(_url: str) -> None:
        pytest.fail("the browser opened without a callback server")

    with (
        socket.create_server(("127.0.0.1", CALLBACK.port or 0)),
        pytest.raises(SignInError) as error,
    ):
        twitch_pkce.sign_in("app", browser)
    assert error.value.code is SignInFailure.CALLBACK_UNAVAILABLE


def test_authorization_code_stays_out_of_stderr(
    requests: list[dict[str, str]], capfd: pytest.CaptureFixture[str]
) -> None:
    def browser(url: str) -> None:
        query = {"state": state_of(url), "code": "one-code"}
        threading.Thread(target=call, args=(query,), daemon=True).start()

    twitch_pkce.sign_in("app", browser)
    assert len(requests) == 1
    captured = capfd.readouterr()
    assert "one-code" not in captured.out + captured.err


def fake_validation(monkeypatch: pytest.MonkeyPatch, *, scopes: list[str]) -> None:
    class OAuth:
        def __init__(self, **_options: object) -> None:
            pass

        async def validate_token(self, _token: str) -> SimpleNamespace:
            app = twitch_pkce.PROJECT_CLIENT_ID
            return SimpleNamespace(user_id="1", login="newcomer", client_id=app, scopes=scopes)

        async def close(self) -> None:
            pass

    monkeypatch.setattr("twitchio.authentication.oauth.OAuth", OAuth)


def gui_sign_in(profile: Path) -> int:
    return setup_twitch.main(["--gui", "--flow", "browser", "--env-file", str(profile)])


def test_browser_setup_switches_the_account_and_prints_no_secret(
    profile: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def sign_in(client_id: str, open_url: Callable[[str], None]) -> dict[str, object]:
        assert client_id == twitch_pkce.PROJECT_CLIENT_ID
        open_url(f"{twitch_pkce.AUTHORIZE_URL}?state=synthetic")
        return TOKENS

    monkeypatch.setattr(twitch_pkce, "sign_in", sign_in)
    fake_validation(monkeypatch, scopes=["user:read:chat"])
    assert gui_sign_in(profile) == 0
    output = capfd.readouterr().out
    assert [json.loads(line)["type"] for line in output.splitlines()] == ["browser", "success"]
    assert json.loads(output.splitlines()[-1])["login"] == "newcomer"
    assert "new-access" not in output
    assert "new-refresh" not in output
    saved = env.resolve_twitch_env().env
    assert saved[store.LOGIN_KEY] == "newcomer"
    assert saved[store.CLIENT_KEY] == twitch_pkce.PROJECT_CLIENT_ID
    assert saved["OTHER"] == "keep"


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (SignInError(SignInFailure.DENIED), "denied"),
        (twitch_auth.RefreshRejected(), "rejected"),
        (httpx.ConnectError("private"), "network"),
        (None, "rejected"),
    ],
)
def test_failed_browser_setup_keeps_the_saved_account(
    profile: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    failure: Exception | None,
    code: str,
) -> None:
    def sign_in(_client_id: str, _open_url: Callable[[str], None]) -> dict[str, object]:
        if failure is not None:
            raise failure
        return TOKENS

    monkeypatch.setattr(twitch_pkce, "sign_in", sign_in)
    fake_validation(monkeypatch, scopes=[])
    before = profile.read_bytes()
    assert gui_sign_in(profile) == 1
    assert profile.read_bytes() == before
    event = json.loads(capfd.readouterr().out)
    assert (event["type"], event["code"]) == ("error", code)
    assert "private" not in event["message"]


def test_sign_out_removes_only_the_twitch_keys(profile: Path) -> None:
    assert twitch_auth.sign_out() == "missing"
    assert profile.read_text(encoding="utf-8") == "# mine\nOTHER=keep\n"
    assert twitch_auth.sign_out() == "missing"


def test_sign_out_names_credentials_that_stay_active(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(store.CLIENT_KEY, "manual")
    monkeypatch.setenv(store.ACCESS_KEY, "manual")
    assert twitch_auth.sign_out() == "environment"
    assert "old-access" not in profile.read_text(encoding="utf-8")


def test_refresh_keeps_the_account_name_in_the_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(user_paths, "_CURRENT", user_paths.UserDataPaths(tmp_path, portable=True))
    values = ("app", "old-access", "old-refresh", "1", "reader")
    record: dict[str, str] = dict(zip(store.STORED_KEYS, values, strict=True))

    def read(_profile: Path) -> dict[str, str]:
        return record.copy()

    def write(_profile: Path, values: dict[str, str]) -> None:
        record.clear()
        record.update(values)

    def delete(_profile: Path) -> None:
        record.clear()

    def renew(_body: dict[str, str]) -> dict[str, object]:
        return TOKENS

    monkeypatch.setattr(store, "using_windows", lambda: True)
    monkeypatch.setattr(store, "read_windows", read)
    monkeypatch.setattr(store, "write_windows", write)
    monkeypatch.setattr(store, "delete_windows", delete)
    monkeypatch.setattr(twitch_auth, "request_token", renew)
    assert twitch_auth.verify_sign_in().ok
    assert record[store.ACCESS_KEY] == "new-access"
    assert record[store.LOGIN_KEY] == "reader"
    assert twitch_auth.sign_out() == "missing"


class FakeCredentialManager:
    """The two calls of Advapi32 that a deletion makes."""

    def __init__(self, *, deleted: bool, readable: bool) -> None:
        self.targets: list[str] = []

        def delete(target: str, _kind: int, _flags: int) -> bool:
            self.targets.append(target)
            return deleted

        self.CredDeleteW = delete
        self.readable = readable


@pytest.mark.parametrize(
    ("deleted", "readable", "fails"),
    [(True, False, False), (False, False, False), (False, True, True)],
)
def test_vault_deletion_targets_this_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, deleted: bool, readable: bool, fails: bool
) -> None:
    api = FakeCredentialManager(deleted=deleted, readable=readable)

    def read(_profile: Path) -> dict[str, str]:
        return dict.fromkeys(store.STORED_KEYS, "saved") if api.readable else {}

    monkeypatch.setattr(store, "_advapi", lambda: api)
    monkeypatch.setattr(store, "read_windows", read)
    profile = tmp_path / ".env"
    if fails:
        with pytest.raises(store.CredentialStoreError):
            store.delete_windows(profile)
    else:
        store.delete_windows(profile)
    assert api.targets == [store._profile_target(profile)]


@pytest.mark.parametrize(
    ("status", "expected"), [(200, "ok"), (401, "reauth_required"), (503, "temporary")]
)
def test_verification_asks_twitch(
    profile: Path, monkeypatch: pytest.MonkeyPatch, status: int, expected: str
) -> None:
    def get(url: str, *, headers: dict[str, str], timeout: float) -> httpx.Response:
        assert headers == {"Authorization": "OAuth old-access"}
        assert timeout > 0
        return httpx.Response(status, request=httpx.Request("GET", url))

    def refused(_body: dict[str, str]) -> dict[str, object]:
        raise twitch_auth.RefreshRejected

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(twitch_auth, "request_token", refused)
    assert twitch_auth.verify_sign_in().status == expected
    assert "old-access" in profile.read_text(encoding="utf-8")
