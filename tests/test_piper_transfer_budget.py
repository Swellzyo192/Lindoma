"""Deterministic catalog transport checks. No real HTTP, waiting, GUI or audio."""
import hashlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from lindoma.core import model_transport as mt
from lindoma.core import voice_downloader as vd


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Response(io.BytesIO):
    def __init__(self, data, clock, step=0, size=None):
        super().__init__(data)
        self.clock = clock
        self.step = step
        self.headers = {"Content-Length": str(len(data) if size is None else size)}

    def read1(self, count):
        chunk = super().read(count)
        if chunk:
            self.clock.sleep(self.step)
        return chunk


class PiperTransferBudget(unittest.TestCase):
    voice = "en_US-lessac-medium"
    model = b"M" * (4 * 1024 * 1024)
    config = b'{"audio":{"sample_rate":22050}}'

    def setUp(self):
        self.cache = Path(self.enterContext(TemporaryDirectory()))
        self.clock = Clock()
        self.enterContext(patch.object(mt, "time", self.clock))
        self.enterContext(patch.object(vd, "get_logger"))
        self.require_network = self.enterContext(patch("lindoma.core.privacy.require_network"))
        self.sha = hashlib.sha256(self.model).hexdigest()
        pin = (len(self.model), self.sha,
               len(self.config), hashlib.sha256(self.config).hexdigest())
        self.enterContext(patch.dict(vd.PINNED_VOICES, {self.voice: pin}))
        self.model_url, self.config_url = vd.piper_urls(self.voice)

    def test_slow_progressing_pinned_model_is_published_with_verified_config(self):
        # 64 reads of 2.85s each: individual reads stay below the socket
        # timeout, while the complete model takes longer than the old 180s.
        opener = Mock(side_effect=[Response(self.model, self.clock, 2.85),
                                   Response(self.config, self.clock)])
        dest = vd.download_voice(self.voice, self.cache, url_opener=opener)
        self.assertGreater(self.clock.now, mt.FILE_DEADLINE)
        self.assertEqual(dest.read_bytes(), self.model)
        self.assertTrue(vd.is_voice_installed(self.voice, self.cache))
        self.assertEqual([c.args[0] for c in opener.call_args_list],
                         [self.model_url, self.config_url])

    def test_two_transient_interruptions_restart_from_zero_on_same_url(self):
        opener = Mock(side_effect=[
            Response(b"first partial", self.clock, size=len(self.model)),
            Response(b"second partial", self.clock, size=len(self.model)),
            Response(self.model, self.clock),
            Response(self.config, self.clock),
        ])
        dest = vd.download_voice(self.voice, self.cache, url_opener=opener)
        self.assertEqual(dest.read_bytes(), self.model)
        self.assertEqual([c.args[0] for c in opener.call_args_list],
                         [self.model_url] * 3 + [self.config_url])
        self.assertAlmostEqual(self.clock.now, 4.0)
        self.assertEqual(self.require_network.call_count, 4)

    def test_partial_attempts_share_the_deadline_and_preserve_installed_pair(self):
        existing = vd.model_path(self.voice, self.cache)
        existing.write_bytes(self.model)
        vd.config_path(self.voice, self.cache).write_bytes(self.config)
        half = self.model[:len(self.model) // 2]
        opener = Mock(side_effect=[
            Response(half, self.clock, 4.0, len(self.model)),
            Response(self.model, self.clock, 2.85),
        ])
        with self.assertRaises(mt.DownloadError) as error:
            vd.download_voice(self.voice, self.cache, url_opener=opener)
        self.assertEqual((error.exception.code, error.exception.attempts), ("deadline", 2))
        self.assertEqual(opener.call_count, 2)
        self.assertTrue(vd.is_voice_installed(self.voice, self.cache))
        self.assertEqual(len(list(self.cache.iterdir())), 2)

    def test_unregistered_source_or_pin_keeps_the_default_deadline(self):
        alt_url = self.model_url.replace("/rhasspy/", "/other/")
        for url, size, digest, origins in (
            (alt_url, len(self.model), self.sha, mt.PIPER_ORIGINS),
            (self.model_url, len(self.model), "0" * 64, mt.PIPER_ORIGINS),
            (self.model_url, None, self.sha, mt.PIPER_ORIGINS),
            (self.model_url, len(self.model), None, mt.PIPER_ORIGINS),
            (self.model_url, len(self.model), self.sha, mt.PIPER_ORIGINS | {"example.org"}),
        ):
            with self.subTest(url=url, size=size, digest=digest, origin_count=len(origins)):
                dest = self.cache / "stage"
                with self.assertRaises(mt.DownloadError) as error:
                    mt.stream_artifact(url, dest, origins=origins, expected_size=size,
                                       expected_sha256=digest, url_opener=lambda _: Response(
                                           self.model, self.clock, 2.85))
                self.assertEqual((error.exception.code, error.exception.attempts), ("deadline", 1))
                self.assertFalse(dest.exists())

    def test_cancel_during_second_backoff_never_opens_third_request(self):
        def cancel():
            if self.clock.now >= 1.5:
                raise InterruptedError()

        opener = Mock(side_effect=lambda _: Response(b"partial", self.clock, size=len(self.model)))
        with self.assertRaises(InterruptedError):
            vd.download_voice(self.voice, self.cache, url_opener=opener, check_cancelled=cancel)
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_never_offer_an_unbounded_number_of_retries(self):
        opener = Mock(side_effect=lambda _: Response(b"partial", self.clock, size=len(self.model)))
        with self.assertRaises(mt.DownloadError) as error:
            vd.download_voice(self.voice, self.cache, url_opener=opener)
        self.assertEqual((error.exception.code, error.exception.attempts), ("truncated", 3))
        self.assertEqual(opener.call_count, 3)
        self.assertEqual(list(self.cache.iterdir()), [])
