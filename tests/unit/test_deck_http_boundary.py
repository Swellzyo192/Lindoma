"""Offline-only checks for the Stream Deck HTTP trust boundary."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from lindoma.streamdeck.actions import _BODY_LIMIT, StreamDeckActionHandler


class DeckHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_origin_or_path_never_opens_session(self):
        with patch("aiohttp.ClientSession") as sessions:
            for origin in (
                "http://localhost",
                "http://192.0.2.1:8080",
                "http://127.0.0.1:0",
                "http://[::1]:65536",
                "http://user@127.0.0.1",
                "http://[::1]/base",
            ):
                handler = StreamDeckActionHandler(MagicMock(), api_base_url=origin)
                self.assertEqual(await handler._api_json("/status"), {})
            handler = StreamDeckActionHandler(MagicMock())
            for path in ("//other", "/x?token=redacted", "/../admin"):
                self.assertEqual(await handler._api_json(path), {})
            self.assertEqual(await handler._api_json("/status", {"text": "a" * _BODY_LIMIT}), {})
            sessions.assert_not_called()

    async def test_response_policy(self):
        import aiohttp

        for status, encoding, chunks, expected in (
            (302, "identity", [], {}),
            (200, "gzip", [], {}),
            (200, "identity", [b" " * 4096] * 6 + [b"{}"], {}),
            (200, "identity", [b'{"ok":', b"true}"], {"ok": True}),
        ):
            response = AsyncMock(
                status=status,
                headers={"Content-Encoding": encoding},
                content_type="application/json",
            )
            response.__aenter__.return_value = response
            stream = MagicMock()
            stream.__aiter__.return_value = chunks
            response.content.iter_chunked = MagicMock(return_value=stream)
            session = AsyncMock()
            session.__aenter__.return_value = session
            session.post = MagicMock(return_value=response)
            with patch("aiohttp.ClientSession", return_value=session) as factory:
                handler = StreamDeckActionHandler(MagicMock(), api_base_url="http://[::1]:8090/")
                self.assertEqual(await handler._api_json("/status"), expected)
                self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
                self.assertEqual(session.post.call_args.args[0], "http://[::1]:8090/status")
                options = factory.call_args.kwargs
                self.assertFalse(options["trust_env"])
                self.assertFalse(options["auto_decompress"])
                self.assertIsInstance(options["cookie_jar"], aiohttp.DummyCookieJar)
                self.assertEqual(options["timeout"].total, 3)
