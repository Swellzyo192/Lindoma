"""Regression probes for the private+RC4 security merge; only synthetic fixtures."""
import asyncio
import hashlib
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch, Mock

import httpx

from lindoma.core import community_voices as cv, diagnostics, twitch_auth
from lindoma.core.message_filters import MessageFilter, FilterSettings
from lindoma.plugins import audio
from tests.test_audio_plugin_core import signal, S
from tests.test_community_voices import model, CFG


class FiltersFromRC4(unittest.TestCase):
    def test_domain_and_code_distinction(self):
        checker = MessageFilter(FilterSettings())
        for text in ("example.com", "discord.gg/abc", "socket.io/chat", "example.com.",
                     "exam" + chr(0x200b) + "ple.com", "https://example.net"):
            self.assertEqual(checker.check_content(text).reason_code, "link", text)
        for text in ("node.js/React", "main.py/main.js", "asp.net", "файл.тхт", "текст", "-." * 2047 + "z"):
            self.assertEqual(checker.check_content(text).text, text)

    def test_unicode_span_replacements_leave_unrelated_text(self):
        checker = MessageFilter(FilterSettings(swear_words=["проверка", "йод", "aba"],
                                              swear_mode="replace", swear_replacement="метка"))
        text = "до " + "прове" + chr(0x301) + "р" + chr(0x200b) + "ка, " + "и" + chr(0x306) + "од; ababa!"
        self.assertEqual(checker.check_content(text).text, "до метка, метка; метка!")
        self.assertEqual(checker.check_content("сло" + chr(0x301) + "во").text, "сло" + chr(0x301) + "во")
        checker.settings.swear_mode = "skip"
        self.assertEqual(checker.check_content("провер" + chr(0x200b) + "ка").reason_code, "blocked_word")

    def test_full_matching_before_replacement_and_no_second_cooldown(self):
        s = FilterSettings(swear_words=["fixture"], swear_mode="replace", swear_replacement="signal")
        checker = MessageFilter(s, clock=lambda: 0.0)
        checker.mark_seen("viewer")
        self.assertEqual(checker.check("viewer", "fixture").reason_code, "cooldown")
        self.assertEqual(checker.check_content("fixture").text, "signal")
        s.swear_replacement = "example.com"
        self.assertEqual(checker.check_content("fixture").reason_code, "replacement_invalid")

    def test_preset_whole_words_after_invisible_normalization(self):
        from lindoma.core.filter_presets import FilterPreset, _BY_ID, _terms
        # Neutral test-only preset; no change to the production dictionaries.
        preset_id = "fixture"
        with patch.dict(_BY_ID, {preset_id: FilterPreset(
                preset_id, "twitch", "", "", ("проверка", "пример фразы"))}), \
             patch("lindoma.core.filter_presets.enabled_ids", return_value=(preset_id,)):
            _terms.cache_clear()
            self.addCleanup(_terms.cache_clear)
            checker = MessageFilter(FilterSettings(preset_ids=[preset_id]))
            self.assertEqual(checker.check_content("провер" + chr(0x200d) + "ка", platform="twitch").reason_code, "blocked_preset")
            self.assertEqual(checker.check_content("перепроверка", platform="twitch").action, "keep")
            self.assertEqual(checker.check_content("пример фра" + chr(0x301) + "зы", platform="twitch").reason_code, "blocked_preset")
            self.assertEqual(checker.check_content("пример, фразы", platform="twitch").action, "keep")
            self.assertEqual(checker.check_content("проверка", platform="youtube").action, "keep")


class RefreshTransport(unittest.TestCase):
    def test_refresh_uses_fixed_https_and_bounded_stream(self):
        real_client = httpx.AsyncClient
        seen = []
        payload = [b'{"token_type":"bearer","access_token":"synthetic"}']
        headers = {}
        status = [200]

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for chunk in payload:
                    yield chunk

        async def handler(request):
            seen.append(str(request.url))
            self.assertEqual(request.headers["accept-encoding"], "identity")
            self.assertNotIn("Authorization", request.headers)
            return httpx.Response(status[0], headers=headers, stream=Stream())

        def client(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return real_client(**kwargs, transport=httpx.MockTransport(handler))

        with patch("lindoma.core.privacy.require_network"), patch.object(httpx, "AsyncClient", side_effect=client):
            self.assertEqual(twitch_auth._post_refresh({"refresh_token": "fixture"})["access_token"], "synthetic")
            payload[:] = [b"x" * 32769]
            with self.assertRaises(ValueError):
                twitch_auth._post_refresh({})
            status[0] = 302
            headers["location"] = "https://unrelated.invalid/"
            with self.assertRaises(httpx.HTTPStatusError):
                twitch_auth._post_refresh({})
            self.assertEqual(seen, [twitch_auth.TOKEN_URL] * 3)
            status[0] = 401
            with self.assertRaises(twitch_auth.RefreshRejected):
                twitch_auth._post_refresh({})


class RVCSecurity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(audio, "offline_enabled", return_value=False))
        self.enterContext(patch.object(audio, "_BREAKERS", audio.OrderedDict()))

    def test_discovery_only_numeric_loopback_sanitized_and_read_only(self):
        calls = []
        document = {"models": [{"model_id": 1, "loaded_model": r"C:\private\voice.pth"},
                              {"model_id": "safe", "loaded_model": "/private/second.pth"},
                              {"model_id": "../path", "loaded_model": "bad.pth"},
                              {"model_id": "inert", "loaded_model": "<b>name</b>"},
                              {"model_id": "safe", "loaded_model": "duplicate.pth"}]}
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.path, dict(self.headers)))
                body = json.dumps(document).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.025), daemon=True)
        thread.start()
        try:
            with patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
                models = audio.list_models("127.0.0.1", server.server_port)
            self.assertEqual(models[:2], [audio.RvcVoiceModel("1", "voice"), audio.RvcVoiceModel("safe", "second")])
            self.assertEqual(models[2], audio.RvcVoiceModel("inert", "inert"))
            self.assertEqual(len(models), 3)
            self.assertEqual(calls[0][0], "/api/v1/models")
            self.assertNotIn("Authorization", calls[0][1])
            self.assertNotIn("Cookie", calls[0][1])
            with self.assertRaises(audio.PluginError):
                audio.list_models("localhost", server.server_port)
            with patch.object(audio, "offline_enabled", return_value=True), self.assertRaisesRegex(audio.PluginError, "offline"):
                audio.list_models("127.0.0.1", server.server_port)
            self.assertEqual(len(calls), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_breaker_honors_fallback_cancellation_and_retry(self):
        tick = [0.]
        calls = []
        async def convert(wav, s):
            calls.append(s.model_id)
            if len(calls) == 1:
                raise audio.PluginError("rvc_service_unavailable")
            return wav
        with patch.object(audio, "_convert", convert), patch.object(audio, "monotonic", lambda: tick[0]):
            # Fake only the breaker clock; asyncio uses its real clock.
            with self.assertRaisesRegex(audio.PluginError, "unavailable"):
                audio.process_audio(signal(), settings=S)
            reports = []
            self.assertEqual(audio.process_audio(signal(), settings=replace(S, fallback_original=True), on_fallback=reports.append), signal())
            self.assertEqual(reports, ["rvc_service_unavailable"])
            self.assertEqual(calls, ["rvc_01"])
            cancelled = threading.Event(); cancelled.set()
            with self.assertRaises(audio.PluginCancelled):
                audio.process_audio(signal(), settings=replace(S, fallback_original=True), cancel=cancelled)
            self.assertEqual(audio.process_audio(signal(), settings=replace(S, model_id="other")), signal())
            tick[0] = 31.0
            self.assertEqual(audio.process_audio(signal(), settings=S), signal())
        self.assertEqual(calls, ["rvc_01", "other", "rvc_01"])


class CommunityMigration(unittest.TestCase):
    def test_explicit_migration_verifies_both_pins_and_preserves_donor(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "old"; source.mkdir()
            root = Path(work) / "new"
            data = model()
            digest = hashlib.sha256(data).hexdigest()
            config_digest = hashlib.sha256(CFG).hexdigest()
            repo, path = "owner/voices", "ru/demo.onnx"
            legacy_id = "custom-demo-" + hashlib.sha256(f"{repo}/{path}:{digest}".encode()).hexdigest()[:10]
            manifest = {"voices": [dict(repository=repo, path=path, commit="a"*40, language="ru",
                                         model_size=len(data), model_sha256=digest, config_size=len(CFG), config_sha256=config_digest)]}
            receipt = source / "community_voices.json"
            receipt.write_text(json.dumps(manifest))
            old_model = source / (legacy_id + ".onnx")
            old_cfg = source / (legacy_id + ".onnx.json")
            old_model.write_bytes(data); old_cfg.write_bytes(CFG)
            with self.assertRaises(PermissionError):
                cv.import_rc4_pair(root, source, legacy_id)
            self.assertFalse(root.exists())
            old_cfg.write_bytes(CFG[:-1] + b" ")
            with self.assertRaises(ValueError):
                cv.import_rc4_pair(root, source, legacy_id, confirmed=True)
            self.assertFalse(list(root.glob("*.onnx")))
            old_cfg.write_bytes(CFG)
            vid = cv.import_rc4_pair(root, source, legacy_id, confirmed=True)
            self.assertEqual(vid, cv._id(digest, config_digest))
            self.assertEqual(cv.installed_pin(root, vid), (len(data), digest, len(CFG), config_digest))
            self.assertEqual(old_model.read_bytes(), data)
            self.assertEqual(old_cfg.read_bytes(), CFG)
            self.assertEqual(json.loads(receipt.read_bytes()), manifest)


class ApiFavorites(unittest.IsolatedAsyncioTestCase):
    async def test_real_asgi_favorite_flags_and_import_boundary(self):
        from lindoma.core.server import APIServer
        from lindoma.voices.model import Voice, VoiceSource, VoiceQuality
        voices = [Voice(vid, vid, VoiceSource.PIPER, "ru", "Russian", VoiceQuality.MEDIUM)
                  for vid in ("ru_RU-irina-medium", "ru_RU-denis-medium", "custom-donor-1234567890")]
        reg = Mock()
        reg.filter_voices.return_value = voices
        reg.get_voices_by_language.return_value = voices
        reg.is_favorite.side_effect = lambda vid: vid == voices[0].id
        reg.get_favorites.side_effect = AssertionError("catalog rebuilt for each voice")
        server = APIServer(reg)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, client=("127.0.0.1", 50000)),
                                     base_url="http://127.0.0.1:8080") as client:
            for endpoint in ("/api/voices", "/api/voices/ru"):
                response = await client.get(endpoint)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual([(v["id"],v["is_favorite"]) for v in response.json()], [(voices[0].id, True), (voices[1].id, False)])
            response = await client.post("/api/speak", json={"source": "piper", "voice": voices[2].id, "text": "ordinary note"})
            self.assertEqual(response.status_code, 422)
            reg.filter_voices.side_effect = RuntimeError("PRIVATE_PATH")
            response = await client.get("/api/voices")
            self.assertEqual(response.status_code, 500)
            self.assertNotIn("PRIVATE_PATH", response.text)

    async def test_new_fixed_diagnostic_code_is_exported_without_raw_fields(self):
        event = diagnostics._safe_event({"event": "silero_failure", "stage": "no_memory", "text": "private"})
        self.assertEqual(event["stage"], "no_memory")
        self.assertNotIn("text", event)


if __name__ == "__main__":
    unittest.main()
