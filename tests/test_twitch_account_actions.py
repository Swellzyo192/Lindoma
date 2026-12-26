"""Public child-process protocol; synthetic credentials, no remote access."""

import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from lindoma.core import setup_twitch as m
from lindoma.core import twitch_credentials as store


class AccountActions(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.base / "profile" / ".env"
        self.profile.parent.mkdir()
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.settings = self.base / "settings.json"
        self.settings.write_text("{}")
        self.network = self.enterContext(patch.object(m, "_inspect_token", new_callable=AsyncMock))
        self.network.return_value = ("", "fixture_account")
        self.secret = "synthTESTnotReal"
        self.related = (
            store.CLIENT_KEY
            + "=fixture_id\r\n"
            + store.ACCESS_KEY
            + "="
            + self.secret
            + "\r\n"
            + store.LOGIN_KEY
            + "=local_fixture\r\n"
        )
        self.unrelated = b"\xef\xbb\xbf# Keep CRLF\r\nX_PRIVATE=other\r\n"
        self.profile.write_bytes(self.unrelated + self.related.encode() + b"LAST=no-newline")

    def cmd(self, action, expected=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = m.main(
                [
                    "--action",
                    action,
                    "--gui",
                    "--env-file",
                    str(self.profile),
                    "--settings-file",
                    str(self.settings),
                ]
            )
        self.assertEqual(rc, expected)
        self.assertNotIn(self.secret, out.getvalue())
        self.assertNotIn("other", out.getvalue())
        return json.loads(out.getvalue())

    def test_local_status_and_logout_preserve_all_unrelated_bytes(self):
        self.settings.write_text('{"privacy":{"offline":true}}')
        status = self.cmd("status")
        self.assertEqual(
            (status["source"], status["login"], status["configured"]),
            ("profile", "local_fixture", True),
        )
        self.assertFalse(self.cmd("logout")["configured"])
        self.assertEqual(self.profile.read_bytes(), self.unrelated + b"LAST=no-newline")
        self.assertFalse(self.cmd("status")["configured"])
        self.assertFalse(self.cmd("logout")["configured"])
        self.network.assert_not_called()

    def test_environment_pair_cannot_modify_or_reveal_profile(self):
        original = self.profile.read_bytes()
        with patch.dict(os.environ, {store.CLIENT_KEY: "env_id", store.ACCESS_KEY: self.secret}):
            evt = self.cmd("status")
            self.assertEqual((evt["login"], evt["source"]), ("", "environment"))
            self.assertEqual(self.cmd("logout", 1)["code"], "environment_override")
            self.assertEqual(self.cmd("authorize", 1)["code"], "environment_override")
            self.assertEqual(self.cmd("verify")["source"], "environment")
        self.assertEqual(self.profile.read_bytes(), original)

    def test_verify_explicit_readonly_sanitized(self):
        original = self.profile.read_bytes()
        self.assertEqual(self.cmd("verify")["login"], "fixture_account")
        self.network.assert_awaited_once_with(self.secret, "fixture_id")
        self.network.return_value = ("expired", "")
        self.assertEqual(self.cmd("verify", 1)["code"], "expired")
        self.settings.write_text('{"privacy":{"offline":true}}')
        self.assertEqual(self.cmd("verify", 1)["code"], "offline")
        self.assertEqual(self.network.await_count, 2)
        self.assertEqual(original, self.profile.read_bytes())

    def test_vault_logout_exact_selected_target_only(self):
        with (
            patch.object(store, "using_windows", return_value=True),
            patch.object(store, "delete_windows") as delete,
        ):
            self.cmd("logout")
            delete.assert_called_once_with(self.profile)
        self.assertIn(self.secret.encode(), self.profile.read_bytes())

    def test_no_html_metadata_or_raw_error(self):
        self.assertEqual(store.safe_login("x\n<secret>"), "")
        self.assertEqual(store.safe_login("acct_02"), "acct_02")
        for marker, code in (
            ("access_denied", "denied"),
            ("expired_token", "expired"),
            ("invalid_client", "client_invalid"),
            ("slow_down", "slow_down"),
        ):
            exc = ValueError(marker + " " + self.secret)
            self.assertEqual(m._classify(exc, "validation"), code)

    def test_native_authorization_protocol_uses_safe_metadata(self):
        self.settings.write_text("{}")

        class OAuth:
            def __init__(self, **kw):
                pass

            async def device_code_flow(self):
                return {"user_code": "AAA111", "device_code": "test_device", "expires_in": 120}

            async def device_code_authorization(self, **kw):
                return {
                    "access_token": "synthetic_access",
                    "refresh_token": "synthetic_refresh",
                    "expires_in": 1800,
                }

            async def validate_token(self, _):
                return SimpleNamespace(
                    user_id="123", client_id="client", scopes=["user:read:chat"], login="Test_A"
                )

            async def close(self):
                pass

        out = io.StringIO()
        mods = {
            "twitchio": SimpleNamespace(DeviceCodeFlowException=RuntimeError, Scopes=lambda s: s),
            "twitchio.authentication.oauth": SimpleNamespace(OAuth=OAuth),
        }
        with patch.dict("sys.modules", mods), contextlib.redirect_stdout(out):
            self.assertEqual(
                asyncio.run(
                    m.run_setup(
                        "client", env_path=self.profile, gui=True, settings_file=self.settings
                    )
                ),
                0,
            )
        events = list(map(json.loads, out.getvalue().splitlines()))
        self.assertEqual([x["type"] for x in events], ["device_code", "polling", "success"])
        self.assertEqual(events[0]["expires_in"], 120)
        self.assertEqual(events[-1]["login"], "test_a")
        self.assertNotIn("synthetic_access", out.getvalue())
        self.assertNotIn("synthetic_refresh", out.getvalue())
        self.assertNotIn("test_device", out.getvalue())
        self.assertEqual(self.cmd("status")["login"], "test_a")

    def test_validate_http_contract_uses_fixed_route_and_rejects_bad_response(self):
        import httpx

        original = httpx.AsyncClient
        ok = dict(client_id="cid", user_id="42", login="Owner", scopes=["user:read:chat"])
        scenarios = [
            (200, ok, ("", "owner")),
            (200, {**ok, "login": "<b>"}, ("validation", "")),
            (200, {**ok, "client_id": "wrong"}, ("validation", "")),
            (200, {**ok, "scopes": []}, ("validation", "")),
            (401, {}, ("expired", "")),
            (302, {}, ("network", "")),
            (503, {}, ("network", "")),
        ]
        for status, data, expected in scenarios:
            seen = []

            class Raw(httpx.AsyncByteStream):
                async def __aiter__(self):
                    yield json.dumps(data).encode()

            async def handle(req):
                seen.append(req)
                return httpx.Response(
                    status, stream=Raw(), headers={"Location": "https://example.invalid/"}
                )

            def client(**kw):
                self.assertFalse(kw["trust_env"])
                self.assertFalse(kw["follow_redirects"])
                return original(transport=httpx.MockTransport(handle), **kw)

            with (
                self.subTest(status=status, data=data.get("login")),
                patch.object(httpx, "AsyncClient", side_effect=client),
            ):
                # bypass the class-level stub to exercise the exact production coroutine.
                from importlib import util

                spec = util.spec_from_file_location("lindoma.core._account_test_impl", m.__file__)
                module = util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.assertEqual(
                    asyncio.run(module._inspect_token("oauth:" + self.secret, "cid")), expected
                )
            self.assertEqual(len(seen), 1)
            self.assertEqual(str(seen[0].url), "https://id.twitch.tv/oauth2/validate")
            self.assertEqual(seen[0].headers["Authorization"], "OAuth " + self.secret)

    def test_legacy_resolution_never_erases_other_profile(self):
        old = self.base / "legacy"
        old.mkdir()
        legacy = old / ".env"
        legacy.write_text(self.related)
        content = legacy.read_bytes()
        from lindoma import user_paths

        with (
            patch.object(
                user_paths,
                "current",
                return_value=SimpleNamespace(env_file=self.profile, portable=False),
            ),
            patch("lindoma.core.env._repo_root", return_value=old),
        ):
            original = self.profile.read_bytes()
            self.assertEqual(self.cmd("logout", 1)["code"], "legacy_profile")
            self.assertEqual(self.profile.read_bytes(), original)
            self.profile.unlink()
            result = self.cmd("status")
            self.assertEqual(result["source"], "legacy")
            self.assertFalse(result["verified"])
            self.assertEqual(self.cmd("logout", 1)["code"], "legacy_profile")
            self.assertFalse(self.profile.exists())
            self.assertEqual(legacy.read_bytes(), content)
            self.assertTrue(self.cmd("verify")["verified"])
