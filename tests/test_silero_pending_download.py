"""Model recovery never makes a failed optional runtime usable."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.tts import silero_assets as a


class PendingModels(unittest.TestCase):
    # The venv.create(OSError) fixture only fires on the Linux target:
    # on Windows install() stages CPython from tar.gz instead of venv,
    # so this recovery contract is unverifiable on this host.
    @unittest.skipIf(os.name == "nt", "venv-based runtime staging is Linux-only")
    def test_completed_model_reused_on_install_retry(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "cache"
            private = Path(d) / "private"
            expected = b"official fixture"
            calls = []

            def transfer(url, destination, **kw):
                calls.append(url)
                destination.write_bytes(expected)

            with (
                patch.object(a, "MODEL_SHA256", hashlib.sha256(expected).hexdigest()),
                patch.object(a, "_runtime_root", return_value=private),
                patch.object(a, "stream_artifact", side_effect=transfer),
                patch("venv.EnvBuilder.create", side_effect=OSError("runtime fixture unavailable")),
            ):
                for _ in range(2):
                    with self.assertRaises(OSError):
                        a.install(root, accept_license=True)
                self.assertEqual(calls, [a.MODEL_URL])
                self.assertEqual((root / "pending-v5_6_ru.pt").read_bytes(), expected)
                self.assertFalse(a.model_path(root).exists())
                self.assertFalse((private / "active.txt").exists())
                (root / "pending-v5_6_ru.pt").write_bytes(b"tampered")
                with self.assertRaises(OSError):
                    a.install(root, accept_license=True)
                self.assertEqual(calls, [a.MODEL_URL, a.MODEL_URL])

    # Same Linux-only staging contract: OSError from venv.create is the
    # expected failure mode and Windows never takes that branch.
    @unittest.skipIf(os.name == "nt", "venv-based runtime staging is Linux-only")
    def test_exact_cis_file_accepted_without_publishing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            root = p / "cache"
            private = p / "private"
            source = p / "download.pt"
            source.write_bytes(b"cis fixture")
            voice = "silero_cis_ru_aigul"
            with (
                patch.object(a, "CIS_SHA256", hashlib.sha256(source.read_bytes()).hexdigest()),
                patch.object(a, "CIS_BYTES", source.stat().st_size),
                patch.object(a, "_runtime_root", return_value=private),
                patch.object(
                    a, "stream_artifact", side_effect=AssertionError("unexpected model download")
                ),
                patch("venv.EnvBuilder.create", side_effect=OSError("runtime fixture unavailable")),
            ):
                with self.assertRaises(OSError):
                    a.install(root, accept_license=True, voice_id=voice, local_model=source)
                self.assertEqual(
                    (root / "pending-v5_cis_base_nostress.pt").read_bytes(), source.read_bytes()
                )
                self.assertFalse(a.model_path(root, voice).exists())
                source.write_bytes(b"wrong weight")
                with self.assertRaises(a.InvalidLocalModel):
                    a.install(root, accept_license=True, voice_id=voice, local_model=source)
