"""Pinned lexical accent model boundary, mocked native ONNX runtime."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from lindoma.tts import ruaccent_local as r


class FakeSession:
    def get_inputs(self):
        return [SimpleNamespace(name=x) for x in ("input_ids", "attention_mask", "token_type_ids")]

    def get_outputs(self):
        return [SimpleNamespace(name="logits")]

    def run(self, outputs, feed):
        ids = feed["input_ids"]
        assert ids[0, 0] == 2 and ids[0, -1] == 3
        assert feed["attention_mask"].shape == ids.shape
        data = np.zeros((1, ids.shape[1], 3), dtype=np.float32)
        data[:, :, 0] = 2
        vowels = [i for i, v in enumerate(ids[0]) if v in {r.VOCAB[c] for c in r.VOWELS}]
        if vowels:
            data[0, vowels[-1], 1] = 10
        return [data]


class LexicalTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.temp)
        self.data = b"pinned mock lexical graph"
        self.enterContext(
            patch.multiple(r, SIZE=len(self.data), SHA=hashlib.sha256(self.data).hexdigest())
        )
        self.addCleanup(r._session.cache_clear)
        fake = SimpleNamespace(
            SessionOptions=SimpleNamespace, InferenceSession=lambda *a, **kw: FakeSession()
        )
        self.enterContext(patch.dict("sys.modules", {"onnxruntime": fake}))

    def fetch(self, url, target, **kwargs):
        self.assertEqual(kwargs["expected_sha256"], r.SHA)
        self.assertEqual(kwargs["expected_size"], r.SIZE)
        target.write_bytes(self.data)

    def test_explicit_download_and_tamper(self):
        self.assertFalse(r.is_ready(self.root))
        with patch.object(r, "stream_artifact", side_effect=self.fetch) as f:
            path = r.install(self.root)
            self.assertTrue(r.is_ready(self.root))
            self.assertEqual(
                r.accent("Молоко и з+амок @молоко https://t.test/молоко", self.root),
                "Молок+о и з+амок @молоко https://t.test/молоко",
            )
            self.assertEqual(f.call_count, 1)
            path.write_bytes(b"X" + self.data[1:])
            self.assertFalse(r.is_ready(self.root))

    def test_vocab_and_unsafe_input(self):
        self.assertEqual((r.VOCAB["а"], r.VOCAB["ё"]), (12, 44))
        self.assertEqual(
            r._word("тёплый", FakeSession(), {"input_ids", "attention_mask", "token_type_ids"}),
            "т+ёплый",
        )
        self.assertEqual(r._word("зам+ок", FakeSession(), set()), "зам+ок")

    def test_bad_probe_not_published(self):
        bad = SimpleNamespace(
            get_inputs=FakeSession().get_inputs,
            get_outputs=FakeSession().get_outputs,
            run=lambda *a: [np.zeros((1, 8, 3), dtype=np.float32)],
        )
        fake = SimpleNamespace(
            SessionOptions=SimpleNamespace, InferenceSession=lambda *a, **kw: bad
        )
        with (
            patch.dict("sys.modules", {"onnxruntime": fake}),
            patch.object(r, "stream_artifact", side_effect=self.fetch),
            self.assertRaises(ValueError),
        ):
            r.install(self.root)
        self.assertFalse(r._path(self.root).exists())
