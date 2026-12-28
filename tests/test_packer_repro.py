"""Packer reproducibility regressions."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pack_portable as pp  # noqa: E402


def _synthetic_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    (bundle / "dist-info").mkdir(parents=True)
    (bundle / "b.txt").write_text("b")
    (bundle / "a.txt").write_text("a")
    (bundle / "dist-info" / "RECORD").write_text(
        "../../bin/pybabel.exe,sha256=abc,123890\n"
        "../../bin/tabulate.exe,sha256=def,1\n"
        "a.txt,sha256=aaa,1\n",
        encoding="utf-8",
    )
    return bundle


def test_record_has_no_non_shipped_bin_lines(tmp_path):
    bundle = _synthetic_bundle(tmp_path)
    out = tmp_path / "o.zip"
    pp.pack(bundle, out)
    with zipfile.ZipFile(out) as z:
        record = z.read("dist-info/RECORD").decode()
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
    (repo / "pyproject.toml").write_text('version = "0.4.2"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"],
        cwd=repo,
        check=True,
    )
    pp.write_build_info(bundle)
    info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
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
        assert archive.namelist() == ["Lindoma-Portable/lindoma.bat"]


def test_pack_excludes_user_data_and_secrets_at_bundle_root(tmp_path: Path) -> None:
    bundle = tmp_path / "Lindoma-Portable"
    for rel, content in (
        ("lindoma.bat", "echo portable"),
        ("vendor/site-packages/pkg/logs/helper.py", "x = 1"),
        ("config/settings.json", '{"session": {"channel": "user"}}'),
        ("cache/piper/voice.onnx", "model"),
        ("logs/runtime.log", "log"),
        (".env", "LINDOMA_TWITCH_TOKEN=synthetic"),
    ):
        path = bundle / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    output = tmp_path / "release.zip"
    pp.pack(bundle, output, prefix="Lindoma-Portable")

    with zipfile.ZipFile(output) as archive:
        assert archive.namelist() == [
            "Lindoma-Portable/lindoma.bat",
            "Lindoma-Portable/vendor/site-packages/pkg/logs/helper.py",
        ]
