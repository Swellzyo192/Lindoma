import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "kit_builder", Path(__file__).resolve().parents[1] / "scripts/build_silero_offline_kit.py"
)
builder = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = builder
spec.loader.exec_module(builder)


def sha(x):
    return hashlib.sha256(x).hexdigest()


class BuildKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.kit = self.root / "models" / builder.KIT
        self.content = {
            "v5_6_ru.pt": b"official",
            "python.tar.gz": b"runtime",
            "wheels/fake.whl": b"wheel",
        }
        self.rows = [
            builder.Artifact(k, k, sha(v), len(v), 90, frozenset()) for k, v in self.content.items()
        ]
        self.calls = []

    def fetch(self, url, dst, **kw):
        self.calls.append(url)
        dst.write_bytes(self.content[url])

    def test_partial_resume_and_model_reuse(self):
        old = self.root / "local.pt"
        old.write_bytes(b"official")

        def stop(url, dst, **kw):
            if url == "wheels/fake.whl":
                raise RuntimeError("interrupted")
            self.fetch(url, dst, **kw)

        with self.assertRaises(RuntimeError):
            builder.build_kit(self.kit, rows=self.rows, sources=[old], fetch=stop)
        self.assertFalse(self.kit.exists())
        builder.build_kit(self.kit, rows=self.rows, fetch=self.fetch)
        self.assertEqual(self.calls, ["python.tar.gz", "wheels/fake.whl"])
        (self.kit / "v5_6_ru.pt").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            builder.build_kit(self.kit, rows=self.rows, fetch=self.fetch)

    def test_output_is_complete_and_excludes_private_state(self):
        builder.build_kit(self.kit, rows=self.rows, fetch=self.fetch)
        base = {
            "Lindoma.exe": b"launcher",
            "python/pythonw.exe": b"python",
            "src/lindoma/cli.py": b"code",
            "BUILD_INFO.json": b"{}",
            "config/settings.json": b"SECRET",
            "logs/runtime.log": b"SECRET",
            ".env": b"SECRET",
            "cache/x.pt": b"SECRET",
        }
        for k, v in base.items():
            p = self.root / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
        m = {"schema": 1, "algorithm": "sha256", "files": {k: sha(v) for k, v in base.items()}}
        (self.root / "BUNDLE-MANIFEST.json").write_text(json.dumps(m))
        out = self.root / "out.zip"
        builder.make_zip(self.root, self.kit, out, self.rows)
        with zipfile.ZipFile(out) as z:
            prefix = builder.PREFIX + "/"
            self.assertEqual(z.read(prefix + "SILERO-V56-OFFLINE"), b"")
            self.assertEqual(
                z.read(prefix + "models/" + builder.KIT + "/wheels/fake.whl"), b"wheel"
            )
            for n in z.namelist():
                self.assertNotIn(b"SECRET", z.read(n))
            index = json.loads(z.read(prefix + "BUNDLE-MANIFEST.json"))["files"]
            self.assertEqual(
                index,
                {
                    n[len(prefix) :]: sha(z.read(n))
                    for n in z.namelist()
                    if n != prefix + "BUNDLE-MANIFEST.json"
                },
            )
        with self.assertRaises(FileExistsError):
            builder.make_zip(self.root, self.kit, out, self.rows)
        (self.root / "Lindoma.exe").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            builder.make_zip(self.root, self.kit, self.root / "invalid.zip", self.rows)
        self.assertFalse((self.root / "invalid.zip").exists())

    def test_offline_missing_does_not_fetch(self):
        with self.assertRaises(PermissionError):
            builder.build_kit(self.kit, rows=self.rows, fetch=self.fetch, allow_network=False)
        self.assertFalse(self.calls)
