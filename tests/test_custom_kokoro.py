"""Custom ONNX and style import tests with actual NumPy and a fake inference sink."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lindoma.tts import custom_kokoro as ck
from lindoma.tts.kokoro_engine import KokoroEngine
from tests.test_community_voices import blob


def graph(ext=False):
    g = (
        blob(1, blob(4, b"Identity"))
        + b"".join(blob(11, blob(1, n)) for n in (b"tokens", b"style", b"speed"))
        + blob(12, blob(1, b"audio"))
    )
    if ext:
        g += blob(5, blob(13, b"ext"))
    return blob(1, 8) + blob(7, g) + blob(8, blob(2, 13))


class CustomKokoroTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.model = self.root / "model.onnx"
        self.model.write_bytes(graph())
        self.cache = self.root / "cache"

    def test_pair_independent_of_official_and_exact_route(self):
        styles = self.root / "custom.npz"
        data = np.zeros((510, 1, 256), dtype="float32")
        np.savez(styles, af_local=data, bm_local=data)
        ids = ck.import_kokoro_pack(self.model, styles, cache_dir=self.cache)
        self.assertEqual(len(ids), 2)
        self.assertEqual(ck.import_kokoro_pack(self.model, styles, cache_dir=self.cache), ids)
        eng = KokoroEngine(self.cache)
        self.assertTrue(eng._is_model_downloaded(ids[0]))
        self.assertTrue(set(ids) <= {v.id for v in eng.list_voices()})
        eng.ensure_voice(ids[0])
        self.assertFalse(eng.is_ready())

        class Session:
            def __init__(self, m, s):
                self.voices = np.load(s, allow_pickle=False)

            @classmethod
            def from_session(cls, session, s):
                return cls(session, s)

            def get_voices(self):
                return self.voices.files

            def create(self, text, voice, speed, lang):
                assert (
                    voice == "af_local"
                    and lang == "en-us"
                    and self.voices[voice][510].shape == (1, 256)
                )
                return np.full(400, 0.1, dtype=np.float32), 24000

        with (
            patch.dict(sys.modules, {"kokoro_onnx": types.SimpleNamespace(Kokoro=Session)}),
            patch("lindoma.hardware.onnx_backend.create_session", return_value=object()),
        ):
            self.assertTrue(eng.speak("local test", ids[0]).startswith(b"RIFF"))
            ck.resolve(ids[0], self.cache)[0].write_bytes(b"changed")
            with self.assertRaises(ValueError):
                eng.speak("no", ids[0])

    def test_external_tensor_and_nonfinite_rejected(self):
        s = self.root / "af_local.npy"
        np.save(s, np.zeros((511, 1, 256), dtype="float32"))
        self.model.write_bytes(graph(True))
        with self.assertRaises(ValueError):
            ck.import_kokoro_pack(self.model, s, cache_dir=self.cache)
        self.model.write_bytes(graph())
        np.save(s, np.full((511, 1, 256), np.nan, dtype="float32"))
        with self.assertRaises(ValueError):
            ck.import_kokoro_pack(self.model, s, cache_dir=self.cache)
        np.save(s, np.zeros((511, 1, 256), dtype="float32"))
        self.assertEqual(len(ck.import_kokoro_pack(self.model, s, cache_dir=self.cache)), 1)

    def test_raw_bin_one_voice_and_cancel(self):
        f = self.root / "bf_local.bin"
        f.write_bytes(np.zeros((510, 1, 256), dtype="<f4").tobytes())
        ids = ck.import_kokoro_pack(self.model, f, cache_dir=self.cache)
        self.assertEqual(len(ids), 1)
        _, style, key = ck.resolve(ids[0], self.cache)
        with np.load(style, allow_pickle=False) as z:
            self.assertEqual(z[key].shape, (511, 1, 256))
        with self.assertRaises(InterruptedError):
            ck.import_kokoro_pack(
                self.model,
                f,
                cache_dir=self.cache,
                check_cancelled=lambda: (_ for _ in ()).throw(InterruptedError()),
            )
        self.assertEqual([v.id for v in ck.list_custom_voices(self.cache)], ids)

    def test_quota_fails_before_copy(self):
        f = self.root / "af_local.npy"
        np.save(f, np.zeros((511, 1, 256), dtype="<f4"))
        with (
            patch.object(ck, "IMPORT_BUDGET", 1024),
            patch.object(ck, "_copy", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(ValueError, "quota"):
                ck.import_kokoro_pack(self.model, f, cache_dir=self.cache)

    def test_member_count_checked_before_zipfile(self):
        import zipfile

        f = self.root / "styles.npz"
        with zipfile.ZipFile(f, "w") as archive:
            for i in range(129):
                archive.writestr(f"af_{i}.npy", b"")
        with patch.object(zipfile, "ZipFile", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "directory"):
                ck.verify_cached_styles(f)

    def test_pinned_assets_same_size_damage_repair_and_no_native_load(self):
        from lindoma.tts import kokoro_engine as k
        from tests.kokoro_fixture import pair, pins

        model, styles = pair()
        assets = {k.MODEL_URL: model, k.VOICES_URL: styles}
        engine = k.KokoroEngine(self.cache)

        def transfer(url, dest, **kw):
            import hashlib

            self.assertEqual(hashlib.sha256(assets[url]).hexdigest(), kw["expected_sha256"])
            dest.write_bytes(assets[url])
            return len(assets[url])

        with patch.multiple(k, **pins(model, styles)), patch.object(k, "stream_artifact", transfer):
            mp, sp = engine.ensure_model()
            self.assertTrue(engine.is_ready())
            mp.write_bytes(b"0" * len(model))
            self.assertFalse(engine.is_ready())
            with self.assertRaises(k.KokoroModelNotReady):
                engine.speak("not run", "af_heart")
            self.assertEqual(engine.ensure_model()[0].read_bytes(), model)
            sp.write_bytes(b"0" * len(styles))
            self.assertFalse(engine.is_ready())
            self.assertEqual(engine.ensure_model()[1].read_bytes(), styles)
