"""Offline installer safety and platform-lock tests; real voices are not mocked as evidence."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
import venv
from pathlib import Path
from unittest import mock

from lindoma.core.voice_pins import PinnedFile
from lindoma.tts import silero_assets as assets


def _package(content: bytes) -> assets.SileroPackage:
    digest = hashlib.sha256(content).hexdigest()
    return assets.SileroPackage(
        "Test",
        "MIT",
        "https://example.com/",
        PinnedFile("https://models.silero.ai/test.pt", len(content), digest),
    )


class TestSileroSupply(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def replace(self, obj, name, value):
        patcher = mock.patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bundled_offline_pip_bootstrap(self):
        if sys.platform != "linux" or sys.version_info[:2] != (3, 12):
            self.skipTest("Linux CPython 3.12 runtime")
        private = self.tmp / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=False).create(private)
        exe = assets._exe(private)
        self.assertNotEqual(
            subprocess.run([exe, "-I", "-m", "pip", "--version"], capture_output=True).returncode, 0
        )
        out = subprocess.check_output(
            [exe, "-I", "-c", assets._PIP_BOOTSTRAP, "--version"], cwd=self.tmp
        )
        self.assertIn(b"pip", out)

    def test_platform_wheels_cover_exact_cpu_dependencies(self):
        lock = json.loads(
            assets.files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text()
        )
        required = {
            "torch",
            "numpy",
            "fsspec",
            "filelock",
            "jinja2",
            "networkx",
            "sympy",
            "mpmath",
            "typing_extensions",
            "setuptools",
            "markupsafe",
        }
        for platform in ("windows", "linux"):
            wheels = [w for w in lock["wheels"] if w["platform"] in ("any", platform)]
            assert {w["name"].split("-")[0] for w in wheels} == required
            assert len(wheels) == len(required)
            for w in wheels:
                assert len(bytes.fromhex(w["sha256"])) == 32
                assert w["url"].startswith(
                    ("https://files.pythonhosted.org/", "https://download-r2.pytorch.org/")
                )
            assert next(w["name"] for w in wheels if w["name"].startswith("torch-")).startswith(
                "torch-2.15.0+cpu-cp312-"
            )
        assert len(bytes.fromhex(lock["python"]["sha256"])) == 32

    def test_no_license_no_side_effects(self):
        tmp_path = self.tmp
        cache = tmp_path / "Пример установки"
        with self.assertRaisesRegex(ValueError, "CC BY-NC-SA"):
            assets.install(cache)
        assert not cache.exists()

    def test_model_path_digest_and_same_size_corruption(self):
        model = _package(b"good").model
        file = assets.file_path(self.tmp, model)
        file.write_bytes(b"good")
        assert assets._is_exact(file, model.size, model.sha256)
        file.write_bytes(b"gone")
        assert not assets._is_exact(file, model.size, model.sha256)
        file.unlink()
        assert not assets._is_exact(file, model.size, model.sha256)

    def test_partial_runtime_is_not_ready(self):
        tmp_path = self.tmp
        # A leftover directory without the commit marker cannot be selected.
        generation = tmp_path / ("runtime-" + "0" * 32)
        exe = assets._exe(generation)
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"unused")
        assert not assets.python_path(tmp_path).is_file()
        (tmp_path / "active.txt").write_text("../../foreign")
        assert not assets.python_path(tmp_path).is_file()
        (tmp_path / "active.txt").write_text(generation.name)
        assert assets.python_path(tmp_path) == exe

    def test_runtime_archive_does_not_escape(self):
        tmp_path = self.tmp
        for filename in [
            "python/../oops",
            "/python/evil",
            "python/C:/x",
            "python/LPT1.txt",
            "python/a\\b",
        ]:
            with self.subTest(filename=filename):
                archive = tmp_path / "python.tgz"
                with tarfile.open(archive, "w:gz") as t:
                    entry = tarfile.TarInfo(filename)
                    entry.size = 1
                    t.addfile(entry, io.BytesIO(b"x"))
                with self.assertRaises(ValueError):
                    assets._unpack_python(archive, tmp_path / "runtime", lambda: None)
                assert not (tmp_path / "oops").exists()

    def test_repair_receipt_detects_corruption_and_new_files(self):
        tmp_path = self.tmp
        lock = {"lock": "fixture"}
        exe = tmp_path / "test.bin"
        exe.write_bytes(b"good")
        (tmp_path / assets._RECEIPT).write_text(assets._tree_hash(tmp_path, lock, lambda: None))
        assert assets._intact(tmp_path, lock, lambda: None)
        assert not assets._intact(tmp_path, {"lock": "future"}, lambda: None)
        exe.write_bytes(b"gone")
        assert not assets._intact(tmp_path, lock, lambda: None)
        exe.write_bytes(b"good")
        (tmp_path / "surprise").write_bytes(b"")
        assert not assets._intact(tmp_path, lock, lambda: None)

    def test_tar_failure_keeps_previous_runtime(self):
        if sys.platform == "linux" and sys.version_info[:2] != (3, 12):
            self.skipTest("Silero needs CPython 3.12 on Linux")
        tmp_path = self.tmp
        old = tmp_path / ("runtime-" + "1" * 32)
        old.mkdir()
        (tmp_path / "active.txt").write_text(old.name)
        model = assets.file_path(tmp_path, assets.RU.model)
        model.write_bytes(b"old")
        with (
            mock.patch.object(
                assets,
                "stream_artifact",
                side_effect=assets.DownloadError("bad digest", "bad digest"),
            ),
            self.assertRaises(assets.DownloadError),
        ):
            assets.install(tmp_path, accept_license=True)
        assert model.read_bytes() == b"old"
        assert (tmp_path / "active.txt").read_text() == old.name
        assert not list(tmp_path.glob("stage-*"))

    def test_absent_runtime_does_not_import_windows_optional_venv(self):
        import ast

        tree = ast.parse(Path(assets.__file__).read_text("utf8"))
        eager = {
            alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names
        }
        assert not {"torch", "venv", "pip", "ensurepip"} & eager

    def test_all_checks_before_publication_and_retry_without_download(self):
        tmp_path = self.tmp
        # Only network fragments and native execution substituted. Staging, model
        # replacement, OS lock, filesystem receipts and CPU lock are real.
        if sys.platform != "linux" or sys.version_info[:2] != (3, 12):
            self.skipTest("Linux 3.12 fixture")

        def create_stub(self, path):
            exe = assets._exe(path)
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"private-worker-test-fixture")

        self.replace(venv.EnvBuilder, "create", create_stub)
        calls = []

        def fetch(url: str, dest: Path, *, expected_sha256: str, **_kw: object) -> None:
            assert len(expected_sha256) == 64
            calls.append(url)
            dest.write_bytes(content if url == package.model.url else b"wheel")

        content = b"model"
        package = _package(content)
        self.replace(assets, "stream_artifact", fetch)
        self.replace(
            assets, "_run", lambda *args: (_ for _ in ()).throw(RuntimeError("failed smoke"))
        )
        with self.assertRaisesRegex(RuntimeError, "failed smoke"):
            assets.install(tmp_path, package, accept_license=True)
        assert not (tmp_path / "active.txt").exists()
        assert not list(tmp_path.glob("runtime-*"))
        self.replace(assets, "_run", lambda *args: None)
        assert assets.install(tmp_path, package, accept_license=True).read_bytes() == b"model"
        assert assets.python_path(tmp_path).is_file()
        first = (tmp_path / "active.txt").read_bytes()
        calls.clear()
        assets.install(tmp_path, package, accept_license=True)
        assert calls == [] and (tmp_path / "active.txt").read_bytes() == first
        assets.file_path(tmp_path, package.model).write_bytes(b"other")
        assets.install(tmp_path, package, accept_license=True)
        assert calls == [package.model.url]
        assert (tmp_path / "active.txt").read_bytes() == first

    def test_install_lock_released_after_exception(self):
        tmp_path = self.tmp
        with self.assertRaises(LookupError), assets._exclusive(tmp_path):
            with self.assertRaisesRegex(RuntimeError, "уже"):
                with assets._exclusive(tmp_path):
                    pass
            raise LookupError
        with assets._exclusive(tmp_path):
            pass
