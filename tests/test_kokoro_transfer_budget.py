"""Offline regression: exact Kokoro asset pins retain slow working transfers."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from lindoma.core import model_transport as mt
from lindoma.core import standalone_onnx
from lindoma.tts import kokoro_engine as stock, kokoro_ru as ru
from tests.kokoro_fixture import pair, pins
from tests.test_kokoro_ru_secure import graph
from tests.test_piper_transfer_budget import Clock, Response


class KokoroTransferBudget(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(TemporaryDirectory()))
        self.clock = Clock()
        self.enterContext(patch.object(mt, "time", self.clock))
        self.enterContext(patch("lindoma.core.privacy.require_network"))
        self.enterContext(patch.object(stock, "get_logger"))

    def test_slow_stock_pair_completes_through_real_installer(self):
        model, styles = pair()
        # Pad the model's doc_string, preserving the tiny graph fixture.
        model += (bytes((50, 128, 128, 128, 2)) + b"x" * (4 << 20))
        self.enterContext(patch.multiple(stock, **pins(model, styles)))
        open_ = Mock(side_effect=[Response(model, self.clock, 2.85),
                                  Response(styles, self.clock)])
        self.enterContext(patch.object(mt, "open_trusted", open_))
        engine = stock.KokoroEngine(self.cache)
        m, s = engine.ensure_model()
        self.assertGreater(self.clock.now, mt.FILE_DEADLINE)
        self.assertEqual(m.read_bytes(), model)
        self.assertEqual(s.read_bytes(), styles)
        self.assertTrue(engine.is_ready())

    def pin_ru(self):
        remote = ru.GRAPHS["shared"][0]
        self.model = graph() + (bytes((50, 128, 128, 128, 2)) + b"x" * (4 << 20))
        self.sha = hashlib.sha256(self.model).hexdigest()
        self.style = np.zeros((510, 256), dtype="<f4").tobytes()
        style_sha = hashlib.sha256(self.style).hexdigest()
        self.enterContext(patch.multiple(ru, create=True,
            GRAPHS={"shared": (remote, self.sha), "dima": ru.GRAPHS["dima"]},
            GRAPH_BYTES={**getattr(ru, "GRAPH_BYTES", {}), remote: len(self.model)},
            STYLES={**ru.STYLES, "sveta": style_sha, "masha": style_sha}))
        self.enterContext(patch.object(standalone_onnx, "_KOKORO_RU_SHA256",
                                      frozenset({self.sha})))
        return ru.BASE + remote

    def test_slow_russian_shared_package_completes_and_verifies(self):
        model_url = self.pin_ru()
        open_ = Mock(side_effect=[
            Response(b"partial one", self.clock, size=len(self.model)),
            Response(b"partial two", self.clock, size=len(self.model)),
            Response(self.model, self.clock, 2.85),
            Response(self.style, self.clock),
            Response(self.style, self.clock),
        ])
        self.enterContext(patch.object(mt, "open_trusted", open_))
        paths = ru.install_pack(self.cache, ru.VOICE_IDS[:2])
        self.assertEqual(len(paths), 3)
        self.assertGreater(self.clock.now, mt.FILE_DEADLINE)
        self.assertTrue(all(ru.ready(self.cache, voice) for voice in ru.VOICE_IDS[:2]))
        self.assertEqual([call.args[0] for call in open_.call_args_list],
                         [model_url] * 3 + [ru.BASE + "voices/sveta.bin", ru.BASE + "voices/masha.bin"])

    def test_russian_installer_rejects_wrong_announced_graph_size(self):
        self.pin_ru()
        open_ = Mock(return_value=Response(self.model, self.clock, size=len(self.model) + 1))
        self.enterContext(patch.object(mt, "open_trusted", open_))
        with self.assertRaises(mt.DownloadError) as err:
            ru.install(self.cache, ru.VOICE_IDS[0])
        self.assertEqual((err.exception.code, err.exception.attempts), ("size", 1))
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_unrelated_or_unpinned_artifacts_keep_old_budget(self):
        model_url = self.pin_ru()
        wrong = self.sha[1:] + ("1" if self.sha[-1] == "0" else "0")
        for url, origins, digest, size in (
            (model_url, mt.PIPER_ORIGINS, wrong, len(self.model)),
            (model_url, mt.PIPER_ORIGINS, self.sha, None),
            (model_url, mt.PIPER_ORIGINS | {"example.org"}, self.sha, len(self.model)),
            (model_url.replace("zaakirio", "someone"), mt.PIPER_ORIGINS,
             self.sha, len(self.model)),
        ):
            with self.subTest(url=url, origin_count=len(origins), size=size):
                destination = self.cache / "stage"
                with self.assertRaises(mt.DownloadError) as err:
                    mt.stream_artifact(url, destination, origins=origins, expected_size=size,
                                       expected_sha256=digest, url_opener=lambda _: Response(
                                           self.model, self.clock, 2.85))
                self.assertEqual((err.exception.code, err.exception.attempts), ("deadline", 1))
                self.assertFalse(destination.exists())
