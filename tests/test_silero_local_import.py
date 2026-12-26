import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lindoma.tts import silero_assets as assets


class LocalImportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_import_pinned_local_file_without_runtime(self):
        tmp_path = self.root
        source = tmp_path / "скачано.pt"
        source.write_bytes(b"fixture official")
        self.enterContext(
            patch.object(assets, "MODEL_SHA256", hashlib.sha256(source.read_bytes()).hexdigest())
        )
        cache = tmp_path / "cache"
        with self.assertRaises(ValueError):
            assets.import_local_model(cache, source)
        installed = assets.import_local_model(cache, source, accept_license=True)
        assert installed.read_bytes() == source.read_bytes()
        source.write_bytes(b"untrusted")
        with self.assertRaises(ValueError):
            assets.import_local_model(cache, source, accept_license=True)
        assert installed.read_bytes() == b"fixture official"
        assert not list(cache.glob("stage-*"))

    def test_cancel_before_commit(self):
        tmp_path = self.root
        source = tmp_path / "model.pt"
        source.write_bytes(b"x")

        def cancel():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            assets.import_local_model(
                tmp_path / "cache", source, accept_license=True, check_cancelled=cancel
            )
        assert not (tmp_path / "cache" / "v5_6_ru.pt").exists()

    def test_custom_packages_cannot_probe_or_register(self):
        from lindoma.tts import silero_worker

        self.assertEqual(silero_worker.OFFICIAL_SHA256, assets.MODEL_SHA256)
        source = self.root / "sample.pt"
        source.write_bytes(b"benign custom model fixture")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        folder = self.root / "trusted-packages" / digest
        folder.mkdir(parents=True)
        (folder / "model.pt").write_bytes(source.read_bytes())
        import json

        (folder / "trust.json").write_text(
            json.dumps(
                dict(
                    v=1,
                    digest=digest,
                    size=source.stat().st_size,
                    speakers=["aidar"],
                    local_trust=True,
                )
            )
        )
        with patch.object(assets, "_run") as run:
            for consent in [False, True]:
                with self.assertRaises(ValueError):
                    assets.import_trusted_package(
                        self.root, source, ["aidar"], trust_executable=consent
                    )
            run.assert_not_called()
        self.assertEqual(assets.custom_records(self.root), {})
        with self.assertRaisesRegex(ValueError, "unapproved"):
            silero_worker._load(source, digest, source.stat().st_size)
