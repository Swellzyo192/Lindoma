"""Offline checkpoints for the actual add/install/import path (no physical playback)."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.core import community_voices as cv
from lindoma.core.community_transport import public_ip, url_parts
from lindoma.core.voice_downloader import is_voice_installed


def blob(field, data):
    if isinstance(data, int):
        return bytes([field * 8, data])
    return bytes([field * 8 + 2, len(data)]) + data


def model(label=b"test", *, ext=False):
    graph = blob(1, blob(4, b"Identity")) + blob(2, label)
    for n in (b"input", b"input_lengths", b"scales"):
        graph += blob(11, blob(1, n))
    graph += blob(12, blob(1, b"output"))
    if ext:
        graph += blob(5, blob(13, b"ext"))
    return blob(1, 8) + blob(7, graph) + blob(8, blob(2, 13))


CFG = json.dumps(
    dict(
        audio={"sample_rate": 22050},
        phoneme_id_map={"a": [1]},
        num_symbols=4,
        num_speakers=1,
        espeak={"voice": "ru"},
        language={"code": "ru_RU"},
    )
).encode()


def sha(d):
    return hashlib.sha256(d).hexdigest()


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "cache"
        self.src = Path(self.temp.name) / "src"
        self.src.mkdir()

    def pair(self, name, data):
        path = self.src / (name + ".onnx")
        path.write_bytes(data)
        path.with_name(path.name + ".json").write_bytes(CFG)
        return path

    def test_batch_selectable_distinct_id_duplicate_and_partial(self):
        a, b = self.pair("Алиса", model()), self.pair("Bob", model(b"Bob"))
        ids, errors = cv.import_models(self.root, [a, b, self.src / "missing.onnx"])
        self.assertEqual(len(ids), 2)
        self.assertEqual(len(errors), 1)
        self.assertTrue(all(is_voice_installed(i, self.root) for i in ids))
        self.assertEqual(cv.import_models(self.root, [a])[0], [ids[0]])
        from lindoma.tts.piper_engine import PiperEngine

        engine = PiperEngine(self.root)
        all_voices = {v.id: v for v in engine.list_voices()}
        self.assertEqual(all_voices[ids[0]].name, "Алиса")
        self.assertEqual(engine.ensure_voice(ids[0]), self.root / (ids[0] + ".onnx"))
        self.assertEqual(all_voices[ids[0]].language, "ru_ru")
        (self.root / (ids[0] + ".onnx")).write_bytes(b"changed")
        self.assertFalse(is_voice_installed(ids[0], self.root))
        self.assertEqual(cv.import_models(self.root, [a])[0], [])
        self.assertEqual((self.root / (ids[0] + ".onnx")).read_bytes(), b"changed")

    def test_invalid_models_not_published(self):
        for name, data in [("invalid", b"wrong"), ("external", model(ext=True))]:
            ids, errs = cv.import_models(self.root, [self.pair(name, data)])
            self.assertFalse(ids)
            self.assertTrue(errs)
        self.assertFalse(list(self.root.glob("*.onnx")))

    def test_manifest_html_download_remove_survives(self):
        base = "https://voices.example.org/"
        row = dict(
            name="Демо",
            language="ru",
            model=dict(url="test.onnx", bytes=len(model()), sha256=sha(model())),
            config=dict(url="test.onnx.json", bytes=len(CFG), sha256=sha(CFG)),
        )
        items = {
            base: b'<link rel="lindoma-voices" href="/voices.json">',
            base + "voices.json": json.dumps(dict(format=cv.TAG, voices=[row])).encode(),
            base + "test.onnx": model(),
            base + "test.onnx.json": CFG,
        }
        calls = []

        def transfer(url, write, **kw):
            calls.append(url)
            write(items[url])
            return url

        with patch.object(cv, "transfer", transfer):
            rows = cv.fetch_source(base)
            cv.save_source(self.root, base, rows)
            self.assertEqual(calls, [base, base + "voices.json"])
            vid = rows[0]["id"]
            self.assertFalse(is_voice_installed(vid, self.root))
            self.assertEqual(cv.install_remote(self.root, vid), vid)
            self.assertTrue(is_voice_installed(vid, self.root))
            cv.remove_source(self.root, base)
            self.assertIn(vid, cv.records(self.root))
            self.assertFalse(cv.snapshot(self.root)["sources"])

    def test_bad_digest_rejected(self):
        base = "https://voice.example.org/v.json"
        row = cv._row(
            dict(
                name="A",
                model=dict(url="a.onnx", bytes=len(model()), sha256="0" * 64),
                config=dict(url="a.onnx.json", bytes=len(CFG), sha256=sha(CFG)),
            ),
            base,
        )
        cv.save_source(self.root, base, [row])

        def transfer(url, write, **kw):
            write(CFG if url.endswith(".json") else model())
            return url

        with patch.object(cv, "transfer", transfer), self.assertRaises(ValueError):
            cv.install_remote(self.root, row["id"])
        self.assertFalse(list(self.root.glob("*.onnx")))

    def test_huggingface_revision_lfs_and_git_blob(self):
        base = "https://huggingface.co/example/voices"
        cfg_sha = hashlib.sha1(
            b"blob " + str(len(CFG)).encode() + b"\0" + CFG, usedforsecurity=False
        ).hexdigest()
        doc = dict(
            sha="a" * 40,
            siblings=[
                dict(
                    rfilename="ru/ru_RU-alisa-medium.onnx",
                    size=len(model()),
                    lfs={"sha256": sha(model())},
                ),
                dict(rfilename="ru/ru_RU-alisa-medium.onnx.json", size=len(CFG), blobId=cfg_sha),
            ],
        )

        def transfer(url, write, **kw):
            write(
                json.dumps(doc).encode()
                if "/api/" in url
                else CFG
                if url.endswith(".json")
                else model()
            )
            return url

        with patch.object(cv, "transfer", transfer):
            rows = cv.fetch_source(base)
            self.assertEqual(len(rows), 1)
            self.assertIn("/resolve/" + "a" * 40 + "/", rows[0]["model"]["url"])
            cv.save_source(self.root, base, rows)
            cv.install_remote(self.root, rows[0]["id"])
            self.assertTrue(is_voice_installed(rows[0]["id"], self.root))

    def test_bad_state_preserved(self):
        self.root.mkdir()
        path = self.root / "community-voices.json"
        for data in (b"bad", b'{"sources":[]}', b'{"installed":{"bad":false}}'):
            path.write_bytes(data)
            self.assertFalse(cv.records(self.root))
            with self.assertRaises((ValueError, OSError)):
                cv.save_source(self.root, "https://a.example/x", [])
            self.assertEqual(path.read_bytes(), data)

    def test_restricted_transports(self):
        for s in (
            "https://user@a.example/",
            "http://a.example/",
            "https://a.example/?token=x",
            "https://127.0.0.1/",
        ):
            with self.assertRaises(ValueError):
                url_parts(s)
        for ip in (
            "127.0.0.1",
            "169.254.169.254",
            "10.1.1.1",
            "::1",
            "::ffff:127.0.0.1",
            "224.1.1.1",
        ):
            self.assertFalse(public_ip(ip))
        self.assertTrue(public_ip("1.1.1.1"))


if __name__ == "__main__":
    unittest.main()
