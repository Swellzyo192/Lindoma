"""Public desktop sign-in protocol, using only synthetic account data."""

import asyncio
import contextlib
import io
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from lindoma.core import setup_twitch as setup
from lindoma.core import twitch_pkce as p


class PKCEContract(unittest.TestCase):
    def test_project_contract(self):
        self.assertRegex(p.PROJECT_CLIENT_ID, r"^[a-z0-9]{30}$")
        self.assertEqual(p.REDIRECT_URI, "http://localhost:17843/lindoma/oauth/callback")
        state = "S" * 43
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        url = p.authorize_url("project", state, verifier)
        self.assertTrue(p.is_authorize_url(url, "project"))
        self.assertFalse(p.is_authorize_url(url, "different"))
        self.assertEqual(
            parse_qs(urlsplit(url).query)["code_challenge"],
            ["E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"],
        )
        self.assertNotIn(verifier, url)
        for url2 in [
            url.replace("id.twitch.tv", "invalid.example"),
            url + "&state=other",
            url.replace("user%3Aread%3Achat", "user%3Awrite%3Achat"),
        ]:
            self.assertFalse(p.is_authorize_url(url2, "project"))

    def test_callback_fields(self):
        def req(q, host=None, path=None):
            return f"GET {path or p.PATH}?{urlencode(q)} HTTP/1.1\r\nHost: {host or 'localhost:' + str(p.PORT)}\r\n\r\n".encode()

        q = {"state": "session", "code": "synthetic"}
        self.assertEqual(p._parse_callback(req(q), "session"), ("code", "synthetic"))
        self.assertEqual(
            p._parse_callback(req({"error": "access_denied", "state": "session"}), "session"),
            ("error", "denied"),
        )
        self.assertIsNone(p._parse_callback(req(q), "old-session"))
        self.assertIsNone(p._parse_callback(req(q, host="other.example"), "session"))
        self.assertIsNone(p._parse_callback(req(q, path="/different"), "session"))

    def test_bridge_output_and_existing_account_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / ".env"
            profile.write_text("OTHER=a\nLINDOMA_TWITCH_TOKEN=previous\n", encoding="utf-8")
            profile.chmod(0o600)
            original = profile.read_bytes()

            async def accept(client_id, verifier, publish):
                self.assertGreaterEqual(len(verifier), 43)
                publish(p.authorize_url(client_id, "S" * 43, verifier), 180)
                return "temporary-code"

            payload = {
                "access_token": "synthetic-access",
                "refresh_token": "synthetic-refresh",
                "expires_in": 7200,
            }
            for validation, expected in [(("validation", ""), 1), (("", "readertest"), 0)]:
                with (
                    patch.object(p, "wait_for_code", accept),
                    patch.object(p, "exchange", AsyncMock(return_value=payload)),
                    patch.object(setup, "_inspect_token", AsyncMock(return_value=validation)),
                    patch.object(setup.credential_store, "using_windows", return_value=False),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    status = setup.main(
                        [
                            "--action",
                            "authorize",
                            "--flow",
                            "pkce",
                            "--gui",
                            "--client-id",
                            "project",
                            "--env-file",
                            str(profile),
                            "--settings-file",
                            str(Path(tmp) / "settings.json"),
                        ]
                    )
                self.assertEqual(status, expected)
                out_text = out.getvalue()
                for secret in (
                    "synthetic-access",
                    "synthetic-refresh",
                    "temporary-code",
                    "previous",
                ):
                    self.assertNotIn(secret, out_text)
                events = [json.loads(line) for line in out_text.splitlines()]
                self.assertTrue(p.is_authorize_url(events[0]["url"], "project"))
                if expected:
                    self.assertEqual(profile.read_bytes(), original)
                else:
                    self.assertEqual(events[-1]["login"], "readertest")
                    self.assertEqual(events[-1]["verified"], True)
                    self.assertIn("OTHER=a", profile.read_text())
                    self.assertIn("synthetic-refresh", profile.read_text())

    def test_authorize_does_not_run_on_offline_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "settings.json"
            profile.write_text('{"privacy":{"offline":true}}')
            with (
                patch.object(p, "wait_for_code", AsyncMock()) as listener,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                rc = setup.main(
                    [
                        "--action",
                        "authorize",
                        "--flow",
                        "pkce",
                        "--gui",
                        "--env-file",
                        str(Path(tmp) / ".env"),
                        "--settings-file",
                        str(profile),
                    ]
                )
            self.assertEqual(rc, 1)
            listener.assert_not_awaited()
            self.assertEqual(json.loads(out.getvalue())["code"], "offline")


class PKCELoopback(unittest.IsolatedAsyncioTestCase):
    async def test_complete_and_cancel_leave_no_listener(self):
        # Ephemeral test port, never Lindoma's registered production port.
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", 0))
            except PermissionError:
                self.skipTest("loopback bind disabled")
            port = sock.getsockname()[1]
        with patch.object(p, "PORT", port):
            for cancel in (False, True):
                url_ready = asyncio.get_running_loop().create_future()
                task = asyncio.create_task(
                    p.wait_for_code("project", "v" * 64, lambda url, ttl: url_ready.set_result(url))
                )
                try:
                    done, _ = await asyncio.wait(
                        (task, url_ready), timeout=2, return_when=asyncio.FIRST_COMPLETED
                    )
                    if task in done:
                        await task
                    self.assertIn(url_ready, done)
                    url = url_ready.result()
                    if cancel:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    else:
                        state = parse_qs(urlsplit(url).query)["state"][0]
                        r, w = await asyncio.open_connection("127.0.0.1", port)
                        w.write(
                            f"GET {p.PATH}?code=code&state={state} HTTP/1.1\r\nHost: localhost:{port}\r\n\r\n".encode()
                        )
                        await w.drain()
                        self.assertEqual(await asyncio.wait_for(task, 2), "code")
                        self.assertIn(b"200 OK", await r.read())
                        w.close()
                        await w.wait_closed()
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                with self.assertRaises(OSError):
                    await asyncio.open_connection("127.0.0.1", port)


class PKCETransport(unittest.IsolatedAsyncioTestCase):
    async def test_token_exchange_uses_only_public_client_fields(self):
        import httpx

        seen = []
        real_client = httpx.AsyncClient

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"token_type":"bearer","access_token":"synthetic"}'

        async def handler(req):
            fields = parse_qs(req.content.decode("ascii"))
            seen.append((str(req.url), req.method, fields))
            self.assertNotIn("Authorization", req.headers)
            return httpx.Response(200, stream=Body())

        def make(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return real_client(**kwargs, transport=httpx.MockTransport(handler))

        with patch.object(httpx, "AsyncClient", side_effect=make):
            result = await p.exchange("project", "one-code", "test-verifier")
        self.assertEqual(result["access_token"], "synthetic")
        self.assertEqual(
            seen,
            [
                (
                    p.TOKEN,
                    "POST",
                    {
                        "client_id": ["project"],
                        "grant_type": ["authorization_code"],
                        "code": ["one-code"],
                        "code_verifier": ["test-verifier"],
                        "redirect_uri": [p.REDIRECT_URI],
                    },
                )
            ],
        )

    async def test_no_browser_launch_if_callback_port_is_busy(self):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", 0))
            except PermissionError:
                self.skipTest("loopback bind disabled")
            sock.listen(1)
            with patch.object(p, "PORT", sock.getsockname()[1]):
                with self.assertRaises(p.FlowError) as err:
                    await p.wait_for_code(
                        "project",
                        "v" * 64,
                        lambda *args: self.fail("browser opened before successful bind"),
                    )
            self.assertEqual(err.exception.args, ("callback_unavailable",))

    async def test_extra_token_scopes_preserve_old_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / ".env"
            profile.write_text("OTHER=untouched\n")
            profile.chmod(0o600)
            with (
                patch.object(p, "wait_for_code", AsyncMock(return_value="code")),
                patch.object(
                    p,
                    "exchange",
                    AsyncMock(
                        return_value={
                            "access_token": "synthetic",
                            "refresh_token": "synthetic",
                            "expires_in": 400,
                            "scope": ["user:read:chat", "user:write:chat"],
                        }
                    ),
                ),
                patch.object(setup, "_inspect_token", AsyncMock()) as inspected,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                rc = await setup.run_pkce(
                    "project", env_path=profile, gui=True, settings_file=Path(tmp) / "s.json"
                )
            self.assertEqual(rc, 1)
            inspected.assert_not_awaited()
            self.assertEqual(json.loads(out.getvalue())["code"], "validation")
            self.assertEqual(profile.read_text(), "OTHER=untouched\n")
