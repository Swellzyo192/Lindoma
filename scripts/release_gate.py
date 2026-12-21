#!/usr/bin/env python3
"""Релизный гейт v0.4.0: сценарий A (portable-бандл) и B (source-режим).

Запуск:  python scripts/release_gate.py --version 0.4.0
Логи:    "=== СЦЕНАРИЙ A/B ===" + итог "GATE: PASS" / "GATE: FAIL".
"""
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
    """Уменьняет громкость 16-битного PCM в WAV-буфере (без зависимостей)."""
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
    """Смоук-синтез через edge (облако): громкость 0.01, буфер в tmp.

    Громкость — параметр вызова, не сохраняется, поэтому «восстановить после»
    нечего; всё равно пишем буфер и удаляем.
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
    # Изолированный PATH: только bundled python + системные каталоги.
    env = dict(os.environ)
    env["PATH"] = f"{BUNDLE / 'python'};C:\\Windows\\System32"
    env["PYTHONPATH"] = f"{src};{BUNDLE / 'vendor' / 'site-packages'}"
    r = subprocess.run([str(py), "-m", "lindoma.cli", "--version"], capture_output=True,
                       text=True, env=env, cwd=str(BUNDLE), timeout=60)
    ver = (r.stdout + r.stderr).strip()
    print(f"  CLI --version: {ver}")
    ok &= version in ver
    port = 18199
    srv = subprocess.Popen([str(py), "-m", "lindoma.core.server"], env={**env, "LINDOMA_PORT": str(port)},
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
    srv = subprocess.Popen([py, "-m", "lindoma.core.server"], env={**os.environ, "LINDOMA_PORT": str(port)},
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

    # B2: portable root + изолированный HOME — каталог и ридер видят ОДНУ модель.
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


def scenario_c(zip_path: str) -> bool:
    """GUI из РАСПАКОВАННОГО архива (offscreen): процесс стартует, окно
    создано (доживает до таймаута в exec-цикле), нет ImportError /
    DLL load failed / TypeError. Смоук edge не заменяет эту проверку."""
    import shutil
    import tempfile
    print("=== СЦЕНАРИЙ C: GUI из распакованного архива ===")
    tmp = Path(tempfile.mkdtemp(prefix="gate_gui_"))
    try:
        import zipfile
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        root = next(tmp.rglob("lindoma.bat"), None)
        bundle = root.parent if root else tmp
        py = bundle / "python" / "python.exe"
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LINDOMA_GUI_SMOKE="1")
        try:
            r = subprocess.run(
                [str(py), "-m", "lindoma.cli", "--gui", "--portable", str(bundle)],
                capture_output=True, text=True, timeout=60, env=env, cwd=str(bundle),
            )
            out, err = r.stdout, r.stderr
            bad = [m for m in ("Traceback", "ImportError", "DLL load failed", "TypeError") if m in err]
            print(f"  exit={r.returncode} GUI_READY={'GUI_READY' in out} bad={bad or 'нет'}")
            ok = r.returncode == 0 and "GUI_READY" in out and not bad
        except subprocess.TimeoutExpired:
            print("  таймаут 60с — FAIL (окно не вышло)")
            ok = False
        print(f"  СЦЕНАРИЙ C: {'PASS' if ok else 'FAIL'}")
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--zip", help="архив для сценария C (GUI из распаковки)")
    ap.add_argument("--only", choices=["A", "B", "C"], help="только один сценарий")
    args = ap.parse_args()
    a = scenario_a(args.version) if args.only in (None, "A") else True
    b = scenario_b(args.version) if args.only in (None, "B") else True
    c = (scenario_c(args.zip) if args.zip else True) if args.only in (None, "C") else True
    print("GATE:", "PASS" if (a and b and c) else "FAIL")
    return 0 if (a and b and c) else 1


if __name__ == "__main__":
    raise SystemExit(main())