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
from pathlib import Path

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

Volume is a call parameter."""
    code = (
        "import asyncio, sys, tempfile, pathlib;"
        f"sys.path.insert(0, {src!r});"
        "import lindoma.core; from lindoma.tts.edge_engine import EdgeTTSEngine;"
        "wav = EdgeTTSEngine().speak('проверка связи', 'ru-RU-DmitryNeural');"
        "import struct as _s; _d = bytearray(wav); _i = wav.find(b'data');"
        "_sz = _s.unpack_from('<I', wav, _i + 4)[0];"
        "[_s.pack_into('<h', _d, _o, int(_s.unpack_from('<h', wav, _o)[0] * 0.01))"
        " for _o in range(_i + 8, min(_i + 8 + _sz, len(wav)) - 1, 2)];"
        "wav = bytes(_d);\n"  # громкость 0.01; буфер временный, восстанавливать нечего
        "p = pathlib.Path(tempfile.gettempdir()) / 'gate_smoke.wav';"
        f"p.write_bytes(wav); print('smoke_bytes', len(wav)); p.unlink()"
    )
    r = subprocess.run([python, "-c", code], capture_output=True, text=True, timeout=60)
    print("  smoke:", (r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr) else "нет вывода")
    return r.returncode == 0


def scenario_a(version: str) -> bool:
    print("=== СЦЕНАРИЙ A: portable-бандл ===")
    ok = True
    py = BUNDLE / "python" / "python.exe"
    src = str(BUNDLE / "src")
    # Isolated PATH: bundled python + system directories only.
    env = dict(os.environ)
    env["PATH"] = f"{BUNDLE / 'python'};C:\\Windows\\System32"
    env["PYTHONPATH"] = f"{src};{BUNDLE / 'vendor' / 'site-packages'}"
    r = subprocess.run([str(py), "-m", "lindoma.cli", "--version"], capture_output=True,
                       text=True, env=env, cwd=str(BUNDLE), timeout=60)
    ver = (r.stdout + r.stderr).strip()
    print(f"  CLI --version: {ver}")
    ok &= version in ver
    port = 18199
    srv = subprocess.Popen([str(py), "-m", "lindoma.cli", "--headless", "--portable", str(BUNDLE),
                             "--port", str(port)], env=env,
                           cwd=str(BUNDLE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    r = subprocess.run([py, "-m", "lindoma.cli", "--version"], capture_output=True, text=True,
                       cwd=str(ROOT), timeout=60)
    ver = (r.stdout + r.stderr).strip()
    print(f"  CLI --version: {ver}")
    ok &= version in ver
    port = 18198
    srv = subprocess.Popen([py, "-m", "lindoma.cli", "--headless", "--port", str(port)], env=os.environ.copy(),
                           cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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

    # B2: portable root + isolated HOME — catalog and reader see ONE model.
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    home = tmp / "home"
    home.mkdir()
    root = tmp / "root"
    root.mkdir()
    pre = {p.relative_to(home) for p in home.rglob("*")}
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
           "APPDATA": str(home), "LOCALAPPDATA": str(home)}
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
    r2 = subprocess.run([py, "-c", code, str(root)], env=env, capture_output=True,
                        text=True, cwd=str(ROOT), timeout=300)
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
    # Use a relative filename in cwd instead of putting the user-supplied path
    # on cmd.exe's command line. The BAT still sees the full non-ASCII path.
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


def _safe_unpack(archive, target):
    """Reject ambiguous/traversing Windows names before extraction."""
    import stat
    from pathlib import PurePosixPath
    from pack_portable import _safe_parts
    seen = set()
    total = 0
    roots = set()
    entries = archive.infolist()
    if not entries or len(entries) > 40000:
        raise ValueError("Invalid portable ZIP entry count")
    for item in entries:
        name = item.filename
        p = PurePosixPath(name)
        if item.is_dir() or p.is_absolute() or len(p.parts) < 2 or name != p.as_posix():
            raise ValueError("Invalid portable ZIP member")
        _safe_parts(p.parts)
        key = name.casefold()
        if key in seen or item.flag_bits & 1:
            raise ValueError("Duplicate or encrypted portable ZIP member")
        seen.add(key)
        roots.add(p.parts[0])
        kind = stat.S_IFMT(item.external_attr >> 16)
        if kind not in {0, stat.S_IFREG}:
            raise ValueError("Non-regular portable ZIP member")
        total += item.file_size
        if total > 2 * 1024**3:
            raise ValueError("Base portable ZIP exceeds extraction limit")
    if len(roots) != 1:
        raise ValueError("Portable ZIP requires a single root")
    archive.extractall(target)
    return target / next(iter(roots))


def _run_exe(bundle, env):
    """Run actual GUI EXE; on timeout terminate only its own process tree."""
    process = subprocess.Popen([str(bundle / "Lindoma.exe")], cwd=bundle, env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    try:
        return process.wait(timeout=90)
    except subprocess.TimeoutExpired:
        system32 = Path(env["SYSTEMROOT"]) / "System32"
        subprocess.run([str(system32 / "taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        process.wait(timeout=10)
        raise


def _check_exe_marker(bundle, version, build_id):
    import json
    import stat
    marker = bundle / "lindoma-exe-smoke.json"
    try:
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 or getattr(info, "st_file_attributes", 0) & 0x400:
            return False
        return json.loads(marker.read_bytes()) == {
            "version": version, "build_id": build_id, "window": "LindomaApp",
            "visible": True, "event_loop": True,
        }
    except (OSError, ValueError):
        return False


def scenario_c(zip_path: Path, version: str) -> bool:
    """Run both user launchers from a relocated release ZIP on Windows."""
    import json
    import tempfile
    import zipfile
    from pack_portable import source_digest, verify_release_layout
    from build_launcher import check_launcher

    if os.name != "nt":
        print("Scenario C requires Windows.")
        return False

    print("=== Scenario C: Windows release archive ===")
    with tempfile.TemporaryDirectory(prefix="Lindoma проверка ") as name:
        tmp = Path(name)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                bundle = _safe_unpack(archive, tmp)
            verify_release_layout(bundle)
            check_launcher(bundle / "Lindoma.exe", version)
            for entry in (
                "Lindoma.exe",
                "python/python.exe",
                "python/pythonw.exe",
                "lindoma.bat",
                "setup_twitch.bat",
                "LICENSE",
                "src/lindoma/voices/voice_index.json",
                "src/lindoma/voices/voice_index_schema.json",
                "src/lindoma/ui/static/mobile-panel.html",
            ):
                if not (bundle / entry).is_file():
                    raise ValueError(f"{entry} is missing from the release")
            info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
            if (not isinstance(info, dict) or info.get("version") != version
                    or info.get("source_sha256") != source_digest(bundle / "src" / "lindoma")):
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
                LINDOMA_EDGE_CATALOG_REFRESH="0",
            )
            expected_build = f"Lindoma {version} · {info['source_sha256'][:12].lower()}"
            # Isolated temporary profile only. Do not make any live network
            # requests during GUI smoke; the pristine manifest was checked above.
            config = bundle / "config/settings.json"
            settings = json.loads(config.read_text(encoding="utf-8"))
            settings["privacy"] = {"offline": True, "refresh_edge_on_start": False}
            config.write_text(json.dumps(settings), encoding="utf-8")
            version_run = _run_launcher(bundle, "lindoma.bat", "--version", env=env)
            build_run = _run_launcher(bundle, "lindoma.bat", "--build-id", env=env)
            deps_run = _run_launcher(bundle, "lindoma.bat", "--check-deps", env=env)
            gui_run = _run_launcher(bundle, "lindoma.bat", env=env)
            setup_run = _run_launcher(bundle, "setup_twitch.bat", "--help", env=env)
            checks = (
                ("version", version_run, f"Lindoma {version}" in version_run.stdout.splitlines()),
                ("build-id", build_run, expected_build in build_run.stdout.splitlines()),
                ("dependencies", deps_run, "0 missing" in deps_run.stdout),
                ("GUI", gui_run, "GUI_READY" in gui_run.stdout and "visible=True" in gui_run.stdout),
                ("Twitch setup CLI", setup_run, "--client-id" in setup_run.stdout),
            )
            ok = True
            for label, result, marker in checks:
                passed = result.returncode == 0 and marker
                print(f"  {label}: {'PASS' if passed else 'FAIL'} (exit {result.returncode})")
                if not passed:
                    print((result.stderr or result.stdout)[-1200:])
                ok &= passed
            marker = bundle / "lindoma-exe-smoke.json"
            if marker.exists():
                raise ValueError("Unexpected stale launcher smoke marker")
            exe_code = _run_exe(bundle, {**env, "LINDOMA_EXE_SMOKE": "1"})
            exe_pass = exe_code == 0 and _check_exe_marker(bundle, version, expected_build)
            print(f"  EXE native GUI: {'PASS' if exe_pass else 'FAIL'} (exit {exe_code})")
            return ok and exe_pass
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
