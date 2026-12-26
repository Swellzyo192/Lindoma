"""Run without speakers, installed RVC, ML weights or outbound requests."""

import asyncio
import io
import struct
import tempfile
import threading
import time
import unittest
import wave
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from lindoma.plugins import audio


def signal():
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(b"\x10\x00" * 1600)
    return out.getvalue()


def metadata(wav):
    chunk = b"LIST" + struct.pack("<I", 12) + b"PRIVATE lore"
    return wav[:4] + struct.pack("<I", len(wav) + len(chunk) - 8) + wav[8:36] + chunk + wav[36:]


S = audio.AudioPluginSettings(enabled=True, model_id="rvc_01")


@contextmanager
def service():
    state = {"calls": [], "status": 200, "body": metadata(signal()), "mime": "audio/wav"}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["calls"].append(
                (
                    self.path,
                    self.rfile.read(int(self.headers["Content-Length"])),
                    dict(self.headers),
                )
            )
            self.send_response(state["status"])
            self.send_header("Content-Type", state["mime"])
            self.send_header("Location", "/unexpected")
            self.end_headers()
            self.wfile.write(state["body"])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.025), daemon=True)
    thread.start()
    try:
        yield replace(S, port=server.server_port), state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class AudioPluginTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.object(
                audio,
                "current",
                lambda: SimpleNamespace(settings_file=Path(temp) / "settings.json"),
            )
        )
        self.enterContext(patch.object(audio, "offline_enabled", lambda: False))

    def test_wire_contract(self):
        s, state = self.enterContext(service())
        self.enterContext(
            patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""})
        )
        clean = signal()
        self.assertEqual(audio.process_audio(metadata(clean), settings=s), clean)
        ((path, body, headers),) = state["calls"]
        self.assertEqual(urlsplit(path).path, "/api/v1/convert")
        self.assertEqual(
            parse_qs(urlsplit(path).query),
            {
                "model_id": ["rvc_01"],
                "pitch": ["0"],
                "index_rate": ["0"],
                "f0_method": ["rmvpe"],
                "output_format": ["wav"],
            },
        )
        self.assertIn(clean, body)
        self.assertNotIn(b"PRIVATE", body)
        self.assertIn(b'name="audio"', body)
        for name in ("model_id", "pitch", "output_format", "index_rate", "f0_method"):
            self.assertNotIn(('name="' + name + '"').encode(), body)
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("Authorization", headers)

    def test_bad_servers(self):
        for changes in (
            dict(status=302),
            dict(status=403),
            dict(mime="text/html"),
            dict(body=b"RIFF"),
            dict(body=signal()[:-1]),
        ):
            with self.subTest(changes=list(changes)), service() as (s, state):
                state.update(changes)
                with self.assertRaises(audio.PluginError):
                    audio.process_audio(signal(), settings=s)
                self.assertEqual(len(state["calls"]), 1)

    def test_bad_settings(self):
        for attr, value in (
            ("host", "localhost"),
            ("host", "127.0.0.2"),
            ("host", "127.0.0.1/"),
            ("enabled", 1),
            ("live_enabled", "true"),
            ("port", False),
            ("model_id", "../x"),
            ("model_id", ""),
            ("model_id", "модель"),
        ):
            with self.subTest(attr=attr), self.assertRaises(audio.PluginError):
                audio.save_plugin_settings(replace(S, **{attr: value}))

    def test_profile(self):
        from lindoma.core.settings_store import read_settings, update_settings

        path = audio.current().settings_file
        update_settings(path, lambda v: v.update({"other": 42}))
        self.assertEqual(audio.read_plugin_settings(), audio.AudioPluginSettings())
        audio.save_plugin_settings(S)
        self.assertEqual(read_settings(path)["other"], 42)
        self.assertEqual(audio.read_plugin_settings(), S)
        update_settings(path, lambda v: v.update({audio._KEY: {"enabled": "false"}}))
        with self.assertRaises(audio.PluginError):
            audio.read_plugin_settings()

    def test_bypass_and_offline(self):
        with patch.object(audio, "_convert", side_effect=AssertionError):
            self.assertEqual(audio.process_audio(b"x"), b"x")
            self.assertEqual(audio.process_audio(b"x", scope="live", settings=S), b"x")
            with patch.object(audio, "offline_enabled", lambda: True):
                with self.assertRaisesRegex(audio.PluginError, "offline"):
                    audio.process_audio(signal(), settings=S)
                reports = []
                self.assertEqual(
                    audio.process_audio(
                        signal(),
                        settings=replace(S, fallback_original=True),
                        on_fallback=reports.append,
                    ),
                    signal(),
                )
                self.assertEqual(reports, ["rvc_offline"])

    def test_cancellation_and_timeout(self):
        entered, closed, event = threading.Event(), threading.Event(), threading.Event()

        async def stalled(*args):
            entered.set()
            try:
                await asyncio.sleep(10)
            finally:
                closed.set()

        self.enterContext(patch.object(audio, "_convert", stalled))

        def cancel():
            if entered.wait(1):
                event.set()

        thread = threading.Thread(target=cancel)
        thread.start()
        with self.assertRaises(audio.PluginCancelled):
            audio.process_audio(signal(), settings=replace(S, fallback_original=True), cancel=event)
        thread.join()
        self.assertTrue(closed.is_set())
        with patch.object(audio, "_TIMEOUT", 0.05):
            t = time.monotonic()
            with self.assertRaisesRegex(audio.PluginError, "timeout"):
                audio.process_audio(signal(), settings=S)
            self.assertLess(time.monotonic() - t, 1)

    def test_busy(self):
        with audio._SLOT, self.assertRaisesRegex(audio.PluginError, "busy"):
            audio.process_audio(signal(), settings=S)
