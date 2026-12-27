"""OS-backed Twitch profile and legacy migration without real secrets or network."""

import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from lindoma import user_paths
from lindoma.core import env, setup_twitch, twitch_auth
from lindoma.core import twitch_credentials as store

_VALUES = {
    store.CLIENT_KEY: "test-client",
    store.ACCESS_KEY: "test-access",
    store.REFRESH_KEY: "test-refresh",
    store.EXPIRES_KEY: "1",
}


@pytest.fixture
def windows(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(user_paths, "_CURRENT", user_paths.UserDataPaths(profile, portable=True))
    monkeypatch.setattr(store, "using_windows", lambda: True)
    records = {}
    monkeypatch.setattr(store, "read_windows", lambda path: records.get(path, {}).copy())
    monkeypatch.setattr(
        store, "write_windows", lambda path, values: records.__setitem__(path, values.copy())
    )
    return user_paths.current().env_file, records


def test_windows_ignores_plaintext_until_explicit_migration(windows):
    target, records = windows
    text = "".join(f"{key}={value}\n" for key, value in _VALUES.items()) + "UNRELATED=keep\n"
    target.write_text(text, encoding="utf-8")
    assert env.resolve_twitch_env().source == "missing"
    assert setup_twitch.main(["--migrate-legacy", str(target), "--yes"]) == 0
    assert target.read_text(encoding="utf-8") == text
    assert records[target] == _VALUES
    assert env.resolve_twitch_env().source == "windows_vault"


def test_windows_refresh_persists_only_in_vault(windows):
    target, records = windows
    records[target] = _VALUES.copy()
    result = twitch_auth.get_valid_token(
        post=lambda body: {
            "access_token": "second",
            "refresh_token": "replacement",
            "expires_in": "999",
        },
        now=lambda: 2,
    )
    assert result.ok and records[target][store.ACCESS_KEY] == "second"
    assert not target.exists()
    assert "second" not in repr(result)


def test_windows_store_unavailable_fails_closed_even_with_file(windows, monkeypatch):
    target, _ = windows
    original = f"{store.CLIENT_KEY}=insecure\n{store.ACCESS_KEY}=insecure\n"
    target.write_text(original, encoding="utf-8")

    def unavailable(*args):
        raise store.CredentialStoreError("backend unavailable, no details")

    monkeypatch.setattr(store, "read_windows", unavailable)
    assert twitch_auth.get_valid_token().status == "config_error"
    assert setup_twitch.main(["--yes", "--client-id", "test-client"]) == 1
    assert target.read_text(encoding="utf-8") == original
    with pytest.raises(store.CredentialStoreError):
        twitch_auth.write_private_env(target, "new")
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_windows_setup_success_stores_secret_without_plaintext(windows, monkeypatch):
    target, records = windows

    class OAuth:
        def __init__(self, **kw):
            pass

        async def device_code_flow(self):
            return {
                "user_code": "D-E-M-O",
                "device_code": "test",
                "verification_uri": "https://www.twitch.tv/activate?public=true&device-code=D-E-M-O",
            }

        async def device_code_authorization(self, **kw):
            return {"access_token": "new", "refresh_token": "another", "expires_in": 600}

        async def validate_token(self, _):
            account = {"user_id": "test", "login": "reader", "client_id": "test-client"}
            return SimpleNamespace(**account, scopes=["user:read:chat"])

        async def close(self):
            pass

    monkeypatch.setattr("twitchio.authentication.oauth.OAuth", OAuth)
    assert await setup_twitch.run_setup("test-client", env_path=target, gui=True) == 0
    assert records[target][store.ACCESS_KEY] == "new"
    assert records[target][store.LOGIN_KEY] == "reader"
    assert not target.exists()


def test_windows_manual_environment_works_without_vault(windows, monkeypatch):
    _, _ = windows
    monkeypatch.setenv(store.CLIENT_KEY, "manual-client")
    monkeypatch.setenv(store.ACCESS_KEY, "manual-access")

    def fail(_):
        pytest.fail("explicit environment pair should not need vault")

    monkeypatch.setattr(store, "read_windows", fail)
    result = twitch_auth.get_valid_token()
    assert result.ok and result.token == "manual-access"


@pytest.mark.skipif(store.using_windows(), reason="POSIX-only file mode")
def test_posix_restricts_existing_file_and_exports_no_variables(tmp_path, monkeypatch):
    monkeypatch.setattr(user_paths, "_CURRENT", user_paths.UserDataPaths(tmp_path, portable=True))
    target = user_paths.current().env_file
    target.write_text(
        "".join(f"{k}={v}\n" for k, v in _VALUES.items()) + "NOT_A_LINDOMA_SETTING=value\n"
    )
    target.chmod(0o644)
    assert env.load_env_file() == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    for key in (*_VALUES, "NOT_A_LINDOMA_SETTING"):
        assert key not in __import__("os").environ


@pytest.mark.parametrize(
    "url",
    [
        "https://www.twitch.tv/activate",
        "https://www.twitch.tv/activate?public=true&device-code=DEMOCODE",
    ],
)
def test_documented_activation_urls(url):
    assert store.is_twitch_activation_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.twitch.tv/activate",
        "https://twitch.example/activate",
        "https://www.twitch.tv.example/activate",
        "https://name@www.twitch.tv/activate",
        "https://www.twitch.tv/elsewhere",
        "https://www.twitch.tv/activate?redirect=example",
        "file:///activate",
        "https://www.twitch.tv:444/activate",
        "https://www.twitch.tv\\@elsewhere/activate",
    ],
)
def test_other_activation_urls_stay_closed(url):
    assert not store.is_twitch_activation_url(url)
