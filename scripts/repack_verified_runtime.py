#!/usr/bin/env python3
"""Reuse only the exact verified 0.5.2a Windows runtime in a fresh staging tree.

This is cross-platform packaging, not native runtime acceptance. Does not
copy any user profile, existing executable, models or app source from the
old ZIP. It compiles a fresh x64 launcher via the pinned NSIS toolchain.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build_portable as bp
from build_launcher import project_version
from pack_portable import verify_bundle_manifest, verify_release_layout, prepare_bundle_manifest, write_build_info
from release_gate import _safe_unpack

BASE_SHA256 = "4d8563869de89a2f8d4314ba5e133cb355910ff2dc9ef5e6089babe985f8da3d"


def file_digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage(base, root, work, variant, compiler_cache=None):
    if file_digest(base) != BASE_SHA256:
        raise ValueError("Old portable ZIP does not match the reviewed 0.5.2a runtime")
    work = pathlib.Path(work)
    if not work.is_dir() or any(work.iterdir()):
        raise ValueError("Runtime reuse staging must be a new empty directory")
    original_root = work / "original"
    original_root.mkdir()
    with zipfile.ZipFile(base) as archive:
        original = _safe_unpack(archive, original_root)
    verify_bundle_manifest(original)
    # Check that the chosen source still pins the same reviewed wheels.
    inventory = json.loads((original / "DEPENDENCIES.json").read_bytes())
    lock = root / "requirements/portable-win.lock"
    hashes = bp.validated_lock(lock)
    if (inventory.get("platform") != "win_amd64"
            or inventory.get("lock_sha256") != file_digest(lock)
            or inventory.get("python", {}).get("sha256") != bp.EMBEDDED_PYTHON_SHA256
            or len(inventory.get("wheels", [])) != 81 or len(inventory.get("packages", [])) != 81
            or any(w["sha256"] not in hashes for w in inventory["wheels"])):
        raise ValueError("Runtime lock or dependency inventory changed; clean official build required")
    bp.ROOT = root
    bp.BUILD_DIR = work / "Lindoma-Portable"
    for name in ("VENDOR", "BIN", "MODELS", "CACHE", "CONFIG", "LOGS"):
        setattr(bp, name + "_DIR", bp.BUILD_DIR / name.lower())
    bp.create_directory_structure()
    shutil.copytree(original/"python", bp.BUILD_DIR/"python")
    shutil.copytree(original/"vendor/site-packages", bp.BUILD_DIR/"vendor/site-packages")
    shutil.copy2(original/"DEPENDENCIES.json", bp.BUILD_DIR/"DEPENDENCIES.json")
    # Old launcher and all app/profile/model files are intentionally never copied.
    bp.bundle_source_code()
    bp.create_settings()
    bp.create_manifest()
    bp.create_launcher()
    bp.bundle_setup_twitch()
    bp.create_setup_twitch_launcher()
    bp.create_exe(compiler_cache=compiler_cache)
    bp.clean_build_junk()
    if variant == "compact":
        bp.prune_qt(bp.VENDOR_DIR / "site-packages")
    write_build_info(bp.BUILD_DIR, source_root=root, variant=variant)
    prepare_bundle_manifest(bp.BUILD_DIR)
    # The stage may still contain explicitly excluded transient lock files.
    # The final packer validates each included byte and the pristine archive
    # is independently re-extracted and checked below.
    return bp.BUILD_DIR


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=pathlib.Path)
    parser.add_argument("--variant", choices=("full", "compact"), default="full")
    parser.add_argument("--out", required=True, type=pathlib.Path)
    parser.add_argument("--compiler-cache", type=pathlib.Path)
    args = parser.parse_args()
    base, output = args.base.resolve(), args.out.resolve()
    if output.exists():
        raise ValueError("Output already exists; choose a fresh archive name")
    with tempfile.TemporaryDirectory(prefix="lindoma-repack-") as name:
        work = pathlib.Path(name)
        stage(base, ROOT, work, args.variant, args.compiler_cache)
        bp.create_zip(variant=args.variant, output=output)
        check_dir = work / "verified"
        check_dir.mkdir()
        with zipfile.ZipFile(output) as archive:
            root = _safe_unpack(archive, check_dir)
        verify_release_layout(root)
    print(f"Verified archived bytes: {output.stat().st_size}, SHA-256 {file_digest(output)}")
    print("Native Windows Gate C/audio have not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
