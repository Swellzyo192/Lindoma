#!/usr/bin/env python3
"""Build a native Windows x64 launcher with an isolated, pinned NSIS toolchain.

Official Debian 13 (trixie) package index pins nsis/nsis-common 3.11-1.
No OS package installation, no system compiler substitution, no execution of
the generated Windows binary on Linux. Native acceptance is a separate gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import tomllib
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
NSIS_VERSION = "v3.11-1"
NSIS_BASE = "https://deb.debian.org/debian/pool/main/n/nsis/"
PACKAGES = {
    "nsis_3.11-1_amd64.deb": ("e6eb6ffb70f0df09e95dedb2d2cf55ad3c2679f7c2ae357d0c00cc4c83178690", 568816),
    "nsis-common_3.11-1_all.deb": ("103a3284c1a5356efa0aba90fdfc391c3cde8e7df8726377cef0f98471584047", 1168188),
}


def digest(path):
    with pathlib.Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def project_version(root=ROOT):
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d*)?", version):
        raise ValueError("Invalid launcher version")
    return version


def numeric_version(version):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:(?:a|b|rc)(\d*))?", version)
    if not m:
        raise ValueError("Invalid launcher version")
    fields = [int(x or "0") for x in m.groups()]
    if any(n > 65535 for n in fields):
        raise ValueError("PE version component out of range")
    return ".".join(map(str, fields))


def _verified(path, sha, size):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != size or digest(path) != sha:
        raise ValueError("NSIS package does not match the pinned official digest")


def _fetch(name, cache):
    sha, size = PACKAGES[name]
    target = cache / name
    if target.exists():
        _verified(target, sha, size)
        return target
    class NoRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    with urllib.request.build_opener(NoRedirects()).open(NSIS_BASE + name, timeout=60) as response:
        payload = response.read(size + 1)
    if len(payload) != size or hashlib.sha256(payload).hexdigest() != sha:
        raise ValueError("NSIS package does not match the pinned official digest")
    with target.open("xb") as stream:
        stream.write(payload)
    return target


def check_launcher(path, version, expected_sha=None):
    """Check x64 GUI PE and expected version resource on the compiler output."""
    path = pathlib.Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Invalid launcher artifact")
    data = path.read_bytes()
    if len(data) < 128 or data[:2] != b"MZ":
        raise ValueError("Not a Windows executable")
    pe = struct.unpack_from("<I", data, 0x3c)[0]
    if pe + 94 > len(data) or data[pe:pe+4] != b"PE\0\0" or struct.unpack_from("<H", data, pe+4)[0] != 0x8664:
        raise ValueError("Launcher must be Windows x64")
    if struct.unpack_from("<H", data, pe+24)[0] != 0x20b or struct.unpack_from("<H", data, pe+24+68)[0] != 2:
        raise ValueError("Launcher must be PE32+ GUI")
    key = "FileVersion\0".encode("utf-16le")
    value = (version + "\0").encode("utf-16le")
    locations = [m.start() for m in re.finditer(re.escape(key), data)]
    if not any(value in data[i+len(key):i+len(key)+128] for i in locations):
        raise ValueError("Launcher FileVersion does not match the application")
    actual_sha = hashlib.sha256(data).hexdigest()
    if expected_sha is not None and (not re.fullmatch(r"[a-f0-9]{64}", expected_sha) or actual_sha != expected_sha):
        raise ValueError("Launcher SHA-256 mismatch")
    return actual_sha


def compile_launcher(out, *, root=ROOT, cache=None, version=None):
    """Cross-compile on Linux x86_64; verify exact Debian packages before use."""
    if platform.system() != "Linux" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("The pinned NSIS compiler is Linux x86_64; cross-compile in CI/WSL and pass the verified EXE to the Windows Portable builder")
    if shutil.which("dpkg-deb") is None:
        raise RuntimeError("dpkg-deb is required to unpack the pinned NSIS compiler")
    root, out = pathlib.Path(root).resolve(), pathlib.Path(out).resolve()
    version = version or project_version(root)
    if not out.parent.is_dir():
        raise ValueError("Launcher output directory must already exist")
    with tempfile.TemporaryDirectory(prefix="lindoma-nsis-") as name:
        tmp = pathlib.Path(name)
        cache = pathlib.Path(cache).resolve() if cache is not None else tmp / "packages"
        cache.mkdir(parents=True, exist_ok=True)
        for package in PACKAGES:
            verified = _fetch(package, cache)
            # Copy immutable, verified bytes into a fresh private staging tree.
            local = tmp / package
            shutil.copyfile(verified, local)
            _verified(local, *PACKAGES[package])
            subprocess.run(["dpkg-deb", "-x", str(local), str(tmp / "tool")], check=True, timeout=30)
        compiler = tmp / "tool/usr/bin/makensis"
        nsis_dir = tmp / "tool/usr/share/nsis"
        env = dict(os.environ, NSISDIR=str(nsis_dir), SOURCE_DATE_EPOCH="0", TZ="UTC")
        for key in ("NSISCONFDIR", "NSISPLUGINDIR", "HOME"):
            env.pop(key, None)
        env["HOME"] = str(tmp)
        # No user or system nsisconf.nsh.
        ver = subprocess.run([str(compiler), "-VERSION"], check=True, capture_output=True,
                             text=True, env=env, timeout=15).stdout.strip()
        if ver != NSIS_VERSION:
            raise RuntimeError("Unexpected NSIS compiler version")
        exe = tmp / "Lindoma.exe"
        subprocess.run([str(compiler), "-NOCONFIG", "-V2",
                        f"-DAPP_VERSION={version}", f"-DNUMERIC_VERSION={numeric_version(version)}",
                        f"-DAPP_ICON={root / 'src/lindoma/assets/lindoma.ico'}",
                        f"-DOUTPUT_EXE={exe}", str(root / "scripts/portable_launcher.nsi")],
                       check=True, timeout=60, env=env, cwd=tmp)
        sha = check_launcher(exe, version)
        # Atomic publication inside the caller-selected staging directory.
        fd, partial = tempfile.mkstemp(prefix=".launcher-", dir=out.parent)
        os.close(fd)
        try:
            shutil.copyfile(exe, partial)
            os.replace(partial, out)
        finally:
            pathlib.Path(partial).unlink(missing_ok=True)
    return {"version": version, "sha256": sha, "compiler": NSIS_VERSION,
            "compiler_packages": {n: sha for n, (sha, _) in PACKAGES.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=pathlib.Path)
    parser.add_argument("--cache", type=pathlib.Path)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    info = compile_launcher(args.out, cache=args.cache)
    args.out.with_suffix(".json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(info, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
