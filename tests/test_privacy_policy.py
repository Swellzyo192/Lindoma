"""Network policy and local log smoke tests; no socket, credential or GUI access."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma import user_paths
from lindoma.core import community_transport, logger, model_transport, privacy
from lindoma.hardware.scanner import HardwareScanner


class TestPrivacyPolicy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = user_paths.UserDataPaths(root=Path(tmp.name), portable=True)
        binding = patch.object(user_paths, "_CURRENT", self.paths)
        binding.start()
        self.addCleanup(binding.stop)

    def test_no_edge_on_start_without_opt_in(self):
        with patch.dict(os.environ, {"LINDOMA_EDGE_CATALOG_REFRESH": ""}):
            self.assertFalse(privacy.edge_refresh_enabled())
            privacy.save_option("refresh_edge_on_start", True)
            self.assertTrue(privacy.edge_refresh_enabled())
        with patch.dict(os.environ, {"LINDOMA_EDGE_CATALOG_REFRESH": "0"}):
            self.assertFalse(privacy.edge_refresh_enabled())
        with patch.dict(os.environ, {"LINDOMA_EDGE_CATALOG_REFRESH": "1"}):
            privacy.save_option("offline", True)
            self.assertFalse(privacy.edge_refresh_enabled())

    def test_no_transfer_or_file_when_offline(self):
        privacy.save_option("offline", True)
        url = "https://example.com/voice"
        dest = self.paths.cache_dir / "never-created"
        with patch.object(community_transport, "PublicTLS", side_effect=AssertionError):
            with self.assertRaises(PermissionError):
                community_transport.transfer(url, None, limit=32, hosts={"example.com"})
        with self.assertRaises(PermissionError):
            model_transport.stream_artifact(
                url,
                dest,
                origins=frozenset({"example.com"}),
                url_opener=lambda _: self.fail("unexpected network"),
            )
        self.assertFalse(dest.exists())

    def test_portable_twitch_setup_blocks_before_credentials_or_network(self):
        from lindoma.core import setup_twitch

        portable = self.paths.root / "other-bundle"
        settings = portable / "config" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"privacy":{"offline":true}}', encoding="utf-8")
        with patch.object(setup_twitch, "resolve_twitch_env", side_effect=AssertionError):
            for args in (
                ["--env-file", str(portable / ".env")],
                ["--settings-file", str(settings)],
            ):
                with patch.object(
                    setup_twitch, "default_env_path", return_value=self.paths.env_file
                ):
                    self.assertEqual(setup_twitch.main(["--gui", *args]), 1)

    def test_refresh_never_posts_in_offline_mode(self):
        from lindoma.core import twitch_auth

        privacy.save_option("offline", True)
        with patch.object(twitch_auth.httpx, "post", side_effect=AssertionError):
            with self.assertRaises(PermissionError):
                twitch_auth._post_refresh({})

    def test_no_automatic_probe(self):
        with (
            patch.object(HardwareScanner, "_check_internet", side_effect=AssertionError),
            patch.object(HardwareScanner, "_ping_latency", side_effect=AssertionError),
            patch.object(HardwareScanner, "_gpu_name", return_value="offline"),
            patch.object(HardwareScanner, "_gpu_vram", return_value=0),
            patch.object(HardwareScanner, "_gpu_available", return_value=False),
        ):
            self.assertFalse(HardwareScanner.scan().internet_available)
            privacy.save_option("offline", True)
            self.assertFalse(HardwareScanner.scan(network_probe=True).internet_available)

    def test_no_stable_identifier_in_events(self):
        logger.configure_logging(self.paths)
        self.addCleanup(logger.reset_logging)
        logger.get_logger("privacy-test", paths=self.paths).chat_message_received(
            platform="twitch",
            channel="private-room",
            user="private-name",
            text="private",
            queue_size=1,
        )
        record = json.loads(
            (self.paths.log_dir / logger.LOG_FILENAME).read_text(encoding="utf-8").strip()
        )
        self.assertEqual(record["text_length"], 7)
        self.assertTrue({"text", "text_hash", "user", "channel"}.isdisjoint(record))
