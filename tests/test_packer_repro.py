"""Packer reproducibility regressions (red at 172fd0e: broken RECORD regex)."""
from __future__ import annotations

import json
import hashlib
import base64
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pack_portable as pp  # noqa: E402


def _synthetic_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    vendor = bundle / "vendor/site-packages"
    record = vendor / "example-1.dist-info/RECORD"
    record.parent.mkdir(parents=True)
    (bundle / "LICENSE").write_text("a")
    (bundle / "PORTABLE.md").write_text("b")
    (vendor / "a.txt").write_bytes(b"a")
    sha = base64.urlsafe_b64encode(hashlib.sha256(b"a").digest()).decode().rstrip("=")
    record.write_text(
        "../../bin/pybabel.exe,sha256=abc,123890\n"
        "../../bin/tabulate.exe,sha256=def,1\n"
        f"a.txt,sha256={sha},1\n"
        "example-1.dist-info/RECORD,,\n", encoding="utf-8")
    return bundle


def test_record_has_no_non_shipped_bin_lines(tmp_path):
    bundle = _synthetic_bundle(tmp_path)
    out = tmp_path / "o.zip"
    pp.pack(bundle, out)
    with zipfile.ZipFile(out) as z:
        record = z.read("vendor/site-packages/example-1.dist-info/RECORD").decode()
    assert "../../bin/" not in record
    assert "a.txt" in record


def test_zip_entries_fixed_date_and_sorted(tmp_path):
    bundle = _synthetic_bundle(tmp_path)
    out = tmp_path / "o.zip"
    pp.pack(bundle, out)
    with zipfile.ZipFile(out) as z:
        infos = z.infolist()
        assert all(i.date_time == pp.FIXED_MTIME for i in infos)
        names = [i.filename for i in infos]
        assert names == sorted(names)


def test_build_info_commit_matches_head(tmp_path):
    repo = tmp_path / "repo"
    bundle = repo / "dist" / "Lindoma-Portable"
    bundle.mkdir(parents=True)
    (repo / "pyproject.toml").write_text('[project]\nversion = "0.4.2"\n', encoding="utf-8")
    (bundle / "src/lindoma").mkdir(parents=True)
    (bundle / "src/lindoma/__init__.py").write_text('__version__ = "0.4.2"\n')
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "x"], cwd=repo, check=True)
    pp.write_build_info(bundle)
    info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    assert info["commit"] == head
    assert info["version"] == "0.4.2"

def test_pack_ignores_other_dist_artifacts_and_preserves_bundle_root(tmp_path):
    import zipfile
    import pack_portable

    dist = tmp_path / "dist"
    bundle = dist / "Lindoma-Portable"
    bundle.mkdir(parents=True)
    (bundle / "lindoma.bat").write_text("echo portable")
    (dist / "old.zip").write_bytes(b"unrelated previous release")
    output = dist / "new.zip"

    pack_portable.pack(bundle, output, prefix=bundle.name)

    with zipfile.ZipFile(output) as archive:
        assert archive.namelist() == ["Lindoma-Portable/BUNDLE-MANIFEST.json", "Lindoma-Portable/lindoma.bat"]


def test_complete_manifest_and_reproducibility(tmp_path):
    import hashlib
    bundle = _synthetic_bundle(tmp_path)
    for name in ("Lindoma.exe", "python/python.exe", "python/native.dll"):
        p = bundle / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"fixture:" + name.encode())
    first, second = tmp_path / "1.zip", tmp_path / "2.zip"
    pp.pack(bundle, first)
    pp.pack(bundle, second)
    assert first.read_bytes() == second.read_bytes()
    target = tmp_path / "unpacked"
    with zipfile.ZipFile(first) as z:
        z.extractall(target)
        data = json.loads(z.read(pp.MANIFEST))
        assert set(data["files"]) == set(z.namelist()) - {pp.MANIFEST}
        assert all(data["files"][p] == hashlib.sha256(z.read(p)).hexdigest() for p in data["files"])
    pp.verify_bundle_manifest(target)
    for phase in ("modified", "missing", "extra"):
        with zipfile.ZipFile(first) as z:
            z.extractall(target)
        if phase == "modified":
            (target / "python/python.exe").write_bytes(b"wrong")
        elif phase == "missing":
            (target / "Lindoma.exe").unlink()
        else:
            (target / "cache").mkdir()
            (target / "cache" / "extra").write_bytes(b"x")
        try:
            pp.verify_bundle_manifest(target)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Gate accepted {phase} bundle")


def test_clean_record_handles_extensionless_scripts_and_keeps_real_bins():
    record = (b'../../bin/tool,sha256=x,10\n../../../Scripts/tool.exe,sha256=x,10\n'
              b'"PyQt6/Qt6/bin/qt,6.dll",sha256=y,20\n')
    assert pp._clean_record(record) == b'"PyQt6/Qt6/bin/qt,6.dll",sha256=y,20\n'


def test_both_bat_require_exact_bundled_python(tmp_path):
    import runpy
    for target, func in (("lindoma.bat", "create_launcher"), ("setup_twitch.bat", "create_setup_twitch_launcher")):
        builder = runpy.run_path(str(ROOT / "build_portable.py"))[func]
        builder.__globals__["BUILD_DIR"] = tmp_path
        builder()
        bat = (tmp_path / target).read_text().lower()
        assert bat.count('set "python=') == 1
        assert 'set "python=%app_dir%python\\python.exe"' in bat
        assert bat.index('if not exist "%python%"') < bat.index("exit /b 2") < bat.index('"%python%" -x')
