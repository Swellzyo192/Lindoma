"""Supply-chain regressions for a fresh full/compact release staging."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import pathlib
import sys
import zipfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pack_portable as pp
from release_gate import _safe_unpack, _check_exe_marker
from build_launcher import numeric_version, check_launcher


def _write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_allowlisted_release_excludes_profiles_and_runtime(tmp_path):
    root = tmp_path / "bundle"
    files = {
        "LICENSE": b"notice", "Lindoma.exe": b"fixture", "src/lindoma/cli.py": b"pass",
        "src/lindoma/.env": b"secret", "cache/file": b"private", "logs/error.txt": b"private",
        "config/twitch.json": b"private", "models/unknown.pt": b"unverified",
        "arbitrary.txt": b"private", "scripts/arbitrary.py": b"private",
    }
    for name, data in files.items():
        _write(root, name, data)
    out = tmp_path / "release.zip"
    pp.pack(root, out)
    with zipfile.ZipFile(out) as z:
        assert set(z.namelist()) == {pp.MANIFEST, "LICENSE", "Lindoma.exe", "src/lindoma/cli.py"}
        z.extractall(tmp_path/"out")
    pp.verify_release_layout(tmp_path/"out")


def test_factory_settings_require_fresh_profile(tmp_path):
    root = tmp_path/"bundle"
    p = _write(root, "config/settings.json", json.dumps(pp.FACTORY_SETTINGS).encode())
    pp.prepare_bundle_manifest(root)
    p.write_text(json.dumps({**pp.FACTORY_SETTINGS, "session":{"channel":"private"}}))
    with pytest.raises(ValueError, match="non-factory"):
        pp.prepare_bundle_manifest(root)


def test_vendor_record_authentication_and_unrecorded_bytes(tmp_path):
    root = tmp_path/"bundle"
    sp = root/"vendor/site-packages"
    data = b"trusted"
    sample = _write(sp, "test/native.dll", data)
    sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
    _write(sp, "test-1.dist-info/RECORD",
           f"test/native.dll,sha256={sha},{len(data)}\ntest-1.dist-info/RECORD,,\n".encode())
    pp.prepare_bundle_manifest(root)
    sample.write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        pp.prepare_bundle_manifest(root)
    sample.write_bytes(data)
    _write(sp, "unrecorded.dll", b"arbitrary")
    with pytest.raises(ValueError, match="Unrecorded"):
        pp.prepare_bundle_manifest(root)


def test_trim_inventory_updates_only_known_qt_record(tmp_path):
    root = tmp_path/"bundle"
    sp = root/"vendor/site-packages"
    data = b"test"
    payload = _write(sp, "PyQt6/unused.dll", data)
    sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
    record = _write(sp, "PyQt6-1.dist-info/RECORD",
           (f"PyQt6/unused.dll,sha256={sha},4\nPyQt6-1.dist-info/RECORD,,\n"
           + "PyQt6-1.dist-info\\RECORD,,\n").encode())
    payload.unlink()
    with pytest.raises(ValueError, match="Missing"):
        pp.prepare_bundle_manifest(root)
    _write(root, pp.TRIM_MANIFEST, json.dumps({"schema":1,"removed":{
        "vendor/site-packages/PyQt6/unused.dll":hashlib.sha256(data).hexdigest(),
    }}).encode())
    pp.prepare_bundle_manifest(root)
    assert record.read_text() == "PyQt6-1.dist-info/RECORD,,\n"


@pytest.mark.parametrize("names", [
    ["root/../escape"], ["root/FILE", "root/file"], ["root/a:b"], ["root/CON.txt"],
    ["first/file", "second/file"], ["root/dir\\file"],
])
def test_safe_unzip_refuses_ambiguous_names(tmp_path, names):
    f = io.BytesIO()
    with zipfile.ZipFile(f,"w") as z:
        for name in names:
            z.writestr(name,b"fixture")
    with zipfile.ZipFile(f) as z, pytest.raises(ValueError):
        _safe_unpack(z,tmp_path)


def test_smoke_marker_requires_exact_identity(tmp_path):
    marker = tmp_path/"lindoma-exe-smoke.json"
    assert not _check_exe_marker(tmp_path,"0.5.3rc1","build")
    marker.write_text(json.dumps({"version":"0.5.3rc1","build_id":"wrong","window":"LindomaApp",
                                  "visible":True,"event_loop":True}))
    assert not _check_exe_marker(tmp_path,"0.5.3rc1","build")
    marker.write_text(json.dumps({"version":"0.5.3rc1","build_id":"build","window":"LindomaApp",
                                  "visible":True,"event_loop":True}))
    assert _check_exe_marker(tmp_path,"0.5.3rc1","build")


def test_launcher_requires_pe_gui_and_version(tmp_path):
    assert numeric_version("0.5.3rc1") == "0.5.3.1"
    assert numeric_version("0.5.2a") == "0.5.2.0"
    invalid = _write(tmp_path,"Lindoma.exe",b"fixture")
    with pytest.raises(ValueError,match="Windows executable"):
        check_launcher(invalid,"0.5.3rc1")
