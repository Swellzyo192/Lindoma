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

from lindoma.tts import silero_assets as assets


class TestSileroSupply(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name) / "cache"
        self.tmp.mkdir()
        self.replace(Path, "home", lambda: Path(temp.name) / "profile")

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
        tmp_path = self.tmp
        file = assets.model_path(tmp_path)
        file.write_bytes(b"good")
        self.replace(assets, "MODEL_SHA256", hashlib.sha256(b"good").hexdigest())
        assert assets.verify_model(file)
        file.write_bytes(b"gone")
        assert not assets.verify_model(file)
        file.unlink()
        assert not assets.verify_model(file)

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
        assert not assets.python_path(tmp_path).is_file()
        with self.assertRaises(ValueError):
            assets.verified_python(tmp_path)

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
        (tmp_path.parent / (tmp_path.name + ".sha256")).write_text(
            assets._tree_hash(tmp_path, lock, lambda: None)
        )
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
        model = assets.model_path(tmp_path)
        model.write_bytes(b"old")
        with (
            mock.patch.object(
                assets, "stream_artifact", side_effect=assets.DownloadError("bad digest")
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

        def fetch(url, dest, **kw):
            assert len(kw["expected_sha256"]) == 64
            calls.append(url)
            dest.write_bytes(b"model" if url == assets.MODEL_URL else b"wheel")

        self.replace(assets, "MODEL_SHA256", hashlib.sha256(b"model").hexdigest())
        self.replace(assets, "stream_artifact", fetch)
        self.replace(
            assets, "_run", lambda *args: (_ for _ in ()).throw(RuntimeError("failed smoke"))
        )
        with self.assertRaisesRegex(RuntimeError, "failed smoke"):
            assets.install(tmp_path, accept_license=True)
        assert not (tmp_path / "active.txt").exists()
        assert not list(tmp_path.glob("runtime-*"))
        self.replace(assets, "_run", lambda *args: None)
        assert assets.install(tmp_path, accept_license=True).read_bytes() == b"model"
        assert assets.python_path(tmp_path).is_file()
        runtime_root = assets._runtime_root(tmp_path)
        assert assets.verified_python(tmp_path).is_file()
        first = (runtime_root / "active.txt").read_bytes()
        calls.clear()
        assets.install(tmp_path, accept_license=True)
        assert calls == [] and (runtime_root / "active.txt").read_bytes() == first
        assets.model_path(tmp_path).write_bytes(b"other")
        assets.install(tmp_path, accept_license=True)
        assert calls == [assets.MODEL_URL] and (runtime_root / "active.txt").read_bytes() == first

    def test_install_lock_released_after_exception(self):
        tmp_path = self.tmp
        with self.assertRaises(LookupError), assets._exclusive(tmp_path):
            with self.assertRaisesRegex(RuntimeError, "уже"):
                with assets._exclusive(tmp_path):
                    pass
            raise LookupError
        with assets._exclusive(tmp_path):
            pass
