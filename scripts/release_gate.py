#!/usr/bin/env python3
"""Release checks for the portable build tree, source mode, and a relocated ZIP."""

from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "dist" / "Lindoma-Portable"


def _scale_wav_volume(wav: bytes, volume: float) -> bytes:
    """Lower the volume of 16-bit PCM in a WAV buffer (no dependencies)."""
    out = bytearray(wav)
    i = wav.find(b"data")
    if i < 0:
        return wav
    size = struct.unpack_from("<I", wav, i + 4)[0]
    start = i + 8
    for off in range(start, min(start + size, len(wav)) - 1, 2):
        sample = struct.unpack_from("<h", wav, off)[0]
        struct.pack_into("<h", out, off, int(sample * volume))
    return bytes(out)


def _http_code(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status
    except Exception:
        return 0


def _smoke(python: str, src: str, port: int) -> bool:
    """Smoke synthesis via edge (cloud): volume 0.01, buffer in tmp.

    Volume is a call parameter.
    """
    code = (
        "import asyncio, sys, tempfile, pathlib;"
        f"sys.path.insert(0, {src!r});"
        "import lindoma.core; from lindoma.tts.edge_engine import EdgeTTSEngine;"
        "wav = EdgeTTSEngine().speak('проверка связи', 'ru-RU-DmitryNeural');"
        "import struct as _s; _d = bytearray(wav); _i = wav.find(b'data');"
        "_sz = _s.unpack_from('<I', wav, _i + 4)[0];"
        "[_s.pack_into('<h', _d, _o, int(_s.unpack_from('<h', wav, _o)[0] * 0.01))"
        " for _o in range(_i + 8, min(_i + 8 + _sz, len(wav)) - 1, 2)];"
        "wav = bytes(_d);\n"
        "p = pathlib.Path(tempfile.gettempdir()) / 'gate_smoke.wav';"
        f"p.write_bytes(wav); print('smoke_bytes', len(wav)); p.unlink()"
    )
    r = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=60)
    print(
        "  smoke:",
        (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr) else "нет вывода",
    )
    return r.returncode == 0


def scenario_a(version: str) -> bool:
    print("=== СЦЕНАРИЙ A: portable-бандл ===")
    ok = True
    py = BUNDLE / "python" / "python.exe"
    src = str(BUNDLE / "src")
    env = dict(os.environ)
    env["PATH"] = f"{BUNDLE / 'python'};C:\\Windows\\System32"
    env["PYTHONPATH"] = f"{src};{BUNDLE / 'vendor' / 'site-packages'}"
    r = subprocess.run(
        [str(py), "-m", "lindoma.cli", "--version"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(BUNDLE),
        timeout=60,
    )
    ver = (r.stdout + r.stderr).strip()
    print(f"  CLI --version: {ver}")
    ok &= version in ver
    port = 18199
    srv = subprocess.Popen(
        [
            str(py),
            "-m",
            "lindoma.cli",
            "--headless",
            "--portable",
            str(BUNDLE),
            "--port",
            str(port),
        ],
        env=env,
        cwd=str(BUNDLE),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    code = 0
    for _ in range(20):
        time.sleep(1)
        code = _http_code(f"http://127.0.0.1:{port}/api/health")
        if code == 200:
            break
    print(f"  /api/health: {code}")
    ok &= code == 200
    ok &= _smoke(str(py), src, port)
    srv.terminate()
    srv.wait(timeout=15)
    print(f"  СЦЕНАРИЙ A: {'PASS' if ok else 'FAIL'}")
    return ok


def scenario_b(version: str) -> bool:
    print("=== СЦЕНАРИЙ B: source-режим ===")
    ok = True
    py = sys.executable
    r = subprocess.run(
        [py, "-m", "lindoma.cli", "--version"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=60,
    )
    ver = (r.stdout + r.stderr).strip()
    print(f"  CLI --version: {ver}")
    ok &= version in ver
    port = 18198
    srv = subprocess.Popen(
        [py, "-m", "lindoma.cli", "--headless", "--port", str(port)],
        env=os.environ.copy(),
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    code = 0
    for _ in range(20):
        time.sleep(1)
        code = _http_code(f"http://127.0.0.1:{port}/api/health")
        if code == 200:
            break
    print(f"  /api/health: {code}")
    ok &= code == 200
    ok &= _smoke(py, str(ROOT / "src"), port)
    srv.terminate()
    srv.wait(timeout=15)

    import tempfile

    tmp = Path(tempfile.mkdtemp())
    home = tmp / "home"
    home.mkdir()
    root = tmp / "root"
    root.mkdir()
    pre = {p.relative_to(home) for p in home.rglob("*")}
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home),
        "LOCALAPPDATA": str(home),
    }
    code = (
        "import sys; sys.path.insert(0, 'src');"
        "from lindoma.user_paths import UserDataPaths, apply_user_paths;"
        "from lindoma.core import voice_downloader as vd;"
        "from lindoma.tts.piper_engine import PIPER_VOICES;"
        "apply_user_paths(UserDataPaths(root=sys.argv[1], portable=True));"
        "vid = PIPER_VOICES[0][0];"
        "vd.download_voice(vid);"
        "from lindoma.core.runtime import _default_engine;"
        "eng = _default_engine('piper');"
        "print('DOWNLOADED', eng._is_model_downloaded(vid));"
        "print('MODEL_IN_ROOT', str(vd.model_path(vid)).startswith(sys.argv[1]));"
    )
    r2 = subprocess.run(
        [py, "-c", code, str(root)],
        env=env,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=300,
    )
    post = {p.relative_to(home) for p in home.rglob("*")}
    out = r2.stdout
    print("  B2:", out.strip().replace("\n", " | "), r2.stderr.strip()[-200:])
    ok &= "DOWNLOADED True" in out and "MODEL_IN_ROOT True" in out and post == pre
    print(f"  СЦЕНАРИЙ B: {'PASS' if ok else 'FAIL'}")
    return ok


def _verify_archive(zip_path: Path, expected_sha256: str) -> str:
    """Return a checked SHA-256 without loading the entire archive into RAM."""
    import hashlib

    with zip_path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected_sha256.lower():
        raise ValueError(f"SHA-256 mismatch (got {actual})")
    return actual


def _run_launcher(bundle: Path, launcher: str, *args: str, env: dict[str, str]):
    # A relative name keeps the user-supplied path off the cmd.exe command line.
    system32 = Path(env["SYSTEMROOT"]) / "System32"
    return subprocess.run(
        [str(system32 / "cmd.exe"), "/d", "/c", ".\\" + launcher, *args],
        cwd=bundle,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )


def _run_exe(bundle: Path, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    command = [str(bundle / "Lindoma.exe"), *args]
    return subprocess.run(
        command, env=env, capture_output=True, encoding="utf-8", timeout=90, check=False
    )


def _launcher_checks(
    bundle: Path, version: str, env: dict[str, str]
) -> tuple[tuple[str, subprocess.CompletedProcess[str], bool], ...]:
    """Start every launcher; each entry has the output condition of its run."""
    version_run = _run_launcher(bundle, "lindoma.bat", "--version", env=env)
    deps_run = _run_launcher(bundle, "lindoma.bat", "--check-deps", env=env)
    gui_run = _run_launcher(bundle, "lindoma.bat", env=env)
    setup_run = _run_launcher(bundle, "setup_twitch.bat", "--help", env=env)
    # Without the smoke variable a lost --version opens the window and times out.
    exe_version_run = _run_exe(bundle, "--version", env={**env, "LINDOMA_GUI_SMOKE": ""})
    exe_gui_run = _run_exe(bundle, env=env)
    return (
        ("version", version_run, f"Lindoma {version}" in version_run.stdout.splitlines()),
        ("dependencies", deps_run, "0 missing" in deps_run.stdout),
        (
            "GUI",
            gui_run,
            "GUI_READY" in gui_run.stdout and "visible=True" in gui_run.stdout,
        ),
        ("Twitch setup CLI", setup_run, "--client-id" in setup_run.stdout),
        ("Lindoma.exe arguments", exe_version_run, True),
        ("Lindoma.exe GUI", exe_gui_run, True),
    )


_FORBIDDEN_ROOT_ENTRIES = frozenset({"cache", "config", "logs", ".env"})
_MAX_LAUNCHER_DEPTH = 2


def _safe_parts(name: str) -> list[str]:
    """Split a ZIP member path and reject traversal, drive prefixes or backslashes."""
    if "\\" in name or name.startswith("/"):
        message = f"Unsafe path in release archive: {name!r}"
        raise ValueError(message)
    parts = [part for part in name.split("/") if part]
    if not parts or any(part in (".", "..") or ":" in part for part in parts):
        message = f"Unsafe path in release archive: {name!r}"
        raise ValueError(message)
    return parts


def _archive_root(entries: list[tuple[str, list[str]]]) -> str | None:
    """Return the single top-level folder owning lindoma.bat, or None for a flat archive."""
    launchers = [parts for _, parts in entries if parts[-1].lower() == "lindoma.bat"]
    if len(launchers) != 1 or len(launchers[0]) > _MAX_LAUNCHER_DEPTH:
        message = "Release archive must contain exactly one lindoma.bat at root or top folder"
        raise ValueError(message)
    return launchers[0][0].lower() if len(launchers[0]) == _MAX_LAUNCHER_DEPTH else None


def _validate_archive_members(archive: zipfile.ZipFile) -> None:
    """Reject unsafe paths, mixed roots and user-data or secret files before extraction."""
    entries = [(info.filename, _safe_parts(info.filename)) for info in archive.infolist()]
    root = _archive_root(entries)
    for name, parts in entries:
        if root is not None:
            if parts[0].lower() != root:
                message = f"Mixed root entries in release archive: {name!r}"
                raise ValueError(message)
            rel_parts = parts[1:]
            if not rel_parts:
                continue
        else:
            rel_parts = parts
        first = rel_parts[0].lower()
        if first in _FORBIDDEN_ROOT_ENTRIES or rel_parts[-1].lower() == ".env":
            message = f"User data or secret in release archive: {name!r}"
            raise ValueError(message)
        if first.endswith(".log"):
            message = f"Log file in release archive: {name!r}"
            raise ValueError(message)


def scenario_c(zip_path: Path, version: str) -> bool:
    """Run the user launchers from a relocated release ZIP on Windows."""
    import json
    import tempfile

    from pack_portable import source_digest

    if os.name != "nt":
        print("Scenario C requires Windows.")
        return False

    print("=== Scenario C: Windows release archive ===")
    with tempfile.TemporaryDirectory(prefix="Lindoma проверка ") as name:
        tmp = Path(name)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                _validate_archive_members(archive)
                archive.extractall(tmp)
            launchers = list(tmp.rglob("lindoma.bat"))
            if len(launchers) != 1:
                raise ValueError("archive must contain exactly one lindoma.bat")
            bundle = launchers[0].parent
            for entry in (
                "python/python.exe",
                "Lindoma.exe",
                "setup_twitch.bat",
                "LICENSE",
                "THIRD-PARTY-NOTICES.txt",
                "src/lindoma/voices/voice_index.json",
                "src/lindoma/voices/voice_index_schema.json",
                "src/lindoma/ui/static/mobile-panel.html",
            ):
                if not (bundle / entry).is_file():
                    raise ValueError(f"{entry} is missing from the release")
            info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
            if (
                not isinstance(info, dict)
                or info.get("version") != version
                or info.get("source_sha256") != source_digest(bundle / "src" / "lindoma")
            ):
                raise ValueError("Build info does not match the shipped application source")
            home = tmp / "clean user"
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith(("LINDOMA_", "PYTHON"))
            }
            env.update(
                PATH=str(Path(env["SYSTEMROOT"]) / "System32"),
                USERPROFILE=str(home),
                HOME=str(home),
                APPDATA=str(home / "AppData" / "Roaming"),
                LOCALAPPDATA=str(home / "AppData" / "Local"),
                QT_QPA_PLATFORM="offscreen",
                LINDOMA_GUI_SMOKE="1",
                LINDOMA_LAUNCHER_SMOKE="1",
            )
            ok = True
            for label, result, marker in _launcher_checks(bundle, version, env):
                passed = result.returncode == 0 and marker
                print(f"  {label}: {'PASS' if passed else 'FAIL'} (exit {result.returncode})")
                if not passed:
                    print((result.stderr or result.stdout)[-1200:])
                ok &= passed
            return ok
        except (OSError, ValueError, zipfile.BadZipFile, subprocess.TimeoutExpired) as exc:
            print(f"Scenario C failed: {exc}")
            return False


def main() -> int:
    import re

    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--zip", type=Path, help="release ZIP for scenario C")
    ap.add_argument("--sha256", help="expected SHA-256 of the release ZIP")
    ap.add_argument("--only", choices=["A", "B", "C"], help="run a single scenario")
    args = ap.parse_args()
    run_c = args.only in (None, "C")
    if run_c:
        if not args.zip or not args.zip.is_file():
            ap.error("scenario C requires an existing --zip")
        if not args.sha256 or not re.fullmatch(r"[a-fA-F0-9]{64}", args.sha256):
            ap.error("scenario C requires an expected --sha256 (64 hexadecimal digits)")
        try:
            actual = _verify_archive(args.zip, args.sha256)
        except (OSError, ValueError) as exc:
            print(f"GATE: FAIL ({exc})")
            return 1
        print(f"Archive SHA-256: {actual}; size: {args.zip.stat().st_size} bytes")
    a = scenario_a(args.version) if args.only in (None, "A") else True
    b = scenario_b(args.version) if args.only in (None, "B") else True
    c = scenario_c(args.zip, args.version) if run_c else True
    print("GATE:", "PASS" if (a and b and c) else "FAIL")
    return 0 if (a and b and c) else 1


if __name__ == "__main__":
    raise SystemExit(main())
