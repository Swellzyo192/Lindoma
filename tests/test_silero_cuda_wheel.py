import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from lindoma.core import model_transport as transport
from lindoma.tts import silero_cuda_assets as gpu


class TestPinnedCudaWheel(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.base / gpu.CUDA_NAME

    def fixture(self, *, dep=None, tag="cp312-cp312-win_amd64", extra_file=None, omit_dll=False):
        deps = list(gpu._DEPS) + ([dep] if dep else [])
        meta = (
            "Name: torch\nVersion: 2.15.0+cu132\nRequires-Python: >=3.11\n"
            + "".join("Requires-Dist: " + d + "\n" for d in deps)
            + "\n"
        ).encode()
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr(gpu._PREFIX + "METADATA", meta)
            z.writestr(gpu._PREFIX + "WHEEL", "Root-Is-Purelib: false\nTag: " + tag + "\n\n")
            for n in sorted(gpu._DLLS)[int(omit_dll) :]:
                z.writestr(n, b"")
            if extra_file:
                z.writestr(extra_file, b"")
        self.enterContext(patch.object(gpu, "CUDA_SIZE", self.path.stat().st_size))
        self.enterContext(
            patch.object(gpu, "CUDA_SHA256", hashlib.sha256(self.path.read_bytes()).hexdigest())
        )
        self.enterContext(
            patch.object(gpu, "CUDA_METADATA_SHA256", hashlib.sha256(meta).hexdigest())
        )

    def test_exact(self):
        self.fixture()
        self.assertEqual(gpu.validate_cuda_wheel(self.path), self.path)

    def test_rejects_mutation_and_wrong_name(self):
        self.fixture()
        with self.path.open("r+b") as f:
            f.write(b"BAD")
        with self.assertRaisesRegex(ValueError, "checksum"):
            gpu.validate_cuda_wheel(self.path)
        with self.assertRaisesRegex(ValueError, "path"):
            gpu.validate_cuda_wheel(self.path.with_name("another.whl"))

    def test_rejects_unexpected_dep_tag_meta_or_missing_dll(self):
        for kwargs in (
            {"dep": "other"},
            {"tag": "cp311-cp311-win_amd64"},
            {"extra_file": "other.dist-info/WHEEL"},
            {"omit_dll": True},
        ):
            with self.subTest(kwargs=kwargs):
                self.fixture(**kwargs)
                with self.assertRaises(ValueError):
                    gpu.validate_cuda_wheel(self.path)

    def test_cancelled_and_no_space(self):
        self.fixture()
        with self.assertRaises(InterruptedError):
            gpu.validate_cuda_wheel(self.path, check_cancelled=Mock(side_effect=InterruptedError))
        with (
            patch.object(gpu.shutil, "disk_usage", return_value=Mock(free=gpu.CUDA_FREE_BYTES - 1)),
            self.assertRaises(OSError),
        ):
            gpu.require_cuda_space(self.base / "new")

    def test_large_transfer_requires_exact_pinned_tuple(self):
        params = dict(
            origins=gpu.CUDA_ORIGINS,
            max_bytes=gpu.CUDA_SIZE,
            expected_size=gpu.CUDA_SIZE,
            expected_sha256=gpu.CUDA_SHA256,
            pinned_runtime_transfer=True,
        )
        for url, delta in (
            (gpu.CUDA_URL, {"expected_sha256": "0" * 64}),
            (gpu.CUDA_URL, {"expected_size": 1}),
            (gpu.CUDA_URL, {"origins": gpu.CUDA_ORIGINS | {"files.pythonhosted.org"}}),
            (gpu.CUDA_URL.replace("cu132/torch", "cu132/other"), {}),
        ):
            opener = Mock()
            with (
                self.subTest(delta=delta),
                patch("lindoma.core.privacy.require_network"),
                self.assertRaises(ValueError),
            ):
                transport.stream_artifact(url, self.path, url_opener=opener, **(params | delta))
            opener.assert_not_called()
