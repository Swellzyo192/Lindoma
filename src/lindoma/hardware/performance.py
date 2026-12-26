"""Local hardware inventory and per-engine routing policy. No network or telemetry.

A GPU inventory result is purely informational: the caller must explicitly supply
backends that passed its own trusted runtime/adapter probe for this engine.
"""

from __future__ import annotations

import math
import os
import re
import stat
import subprocess
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

ENGINES = ("silero", "silero_cis", "kokoro", "piper", "edge")
MAX_THREADS = 16
_MODES = {
    "silero": ("auto", "cpu", "cuda"),
    "silero_cis": ("auto", "cpu", "cuda"),
    "kokoro": ("auto", "cpu", "cuda", "directml"),
    "piper": ("auto", "cpu", "cuda", "directml"),
    "edge": ("cloud",),
}


@dataclass(frozen=True)
class Hardware:
    logical: int
    physical: int | None = None
    ram_gib: float | None = None
    gpu_label: str | None = None
    vram_gib: float | None = None
    cpu_label: str | None = None
    display_adapters: tuple[str, ...] = ()
    driver_version: str | None = None


@dataclass(frozen=True)
class Preference:
    mode: str
    threads: int


@dataclass(frozen=True)
class Plan:
    device: str
    threads: int
    reason: str


class PerformanceUnavailable(RuntimeError):
    """The selected engine/runtime cannot use the explicitly requested device."""


def modes_for(engine):
    try:
        return _MODES[engine]
    except (KeyError, TypeError):
        raise ValueError("Unknown TTS engine") from None


def get_preference(engine, settings=None):
    modes = modes_for(engine)
    if settings is None:
        settings = read_settings(current().settings_file)
    perf = settings.get("performance") if isinstance(settings, Mapping) else None
    raw = perf.get(engine) if isinstance(perf, Mapping) else None
    if not isinstance(raw, Mapping):
        raw = {}
    mode = raw.get("mode", modes[0])
    threads = raw.get("threads", 0)
    return Preference(
        mode if isinstance(mode, str) and mode in modes else modes[0],
        threads if engine != "edge" and type(threads) is int and 0 <= threads <= MAX_THREADS else 0,
    )


def save_preference(engine, mode, threads=0, *, path=None):
    if mode not in modes_for(engine) or type(threads) is not int or not 0 <= threads <= MAX_THREADS:
        raise ValueError("Invalid performance setting")
    if engine == "edge" and threads:
        raise ValueError("Cloud voice has no local inference threads")

    def merge(data):
        perf = data.get("performance")
        perf = dict(perf) if isinstance(perf, dict) else {}
        entry = perf.get(engine)
        perf[engine] = {
            **(entry if isinstance(entry, dict) else {}),
            "mode": mode,
            "threads": threads,
        }
        data["performance"] = perf

    update_settings(path if path is not None else current().settings_file, merge)


@lru_cache(maxsize=1)
def _cpu():
    logical = max(1, (getattr(os, "process_cpu_count", os.cpu_count)() or 1))
    physical = ram = None
    try:
        import psutil

        p = psutil.cpu_count(logical=False)
        physical = min(logical, p) if type(p) is int and p > 0 else None
        ram = round(psutil.virtual_memory().total / 1024**3, 1)
    except (ImportError, OSError, RuntimeError, AttributeError):
        pass
    return Hardware(logical=logical, physical=physical, ram_gib=ram)


def _label(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 160:
        return None
    if not all(c.isprintable() for c in raw) or "<" in raw or ">" in raw:
        return None
    return raw.strip()


def _cpu_name():
    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            ) as key:
                return _label(winreg.QueryValueEx(key, "ProcessorNameString")[0])
        if sys.platform.startswith("linux"):
            with open("/proc/cpuinfo", "rb") as f:
                chunk = f.read(8192).decode("ascii", errors="replace")
            match = re.search(r"^model name[ \t]*:[ \t]*(.+)$", chunk, re.MULTILINE)
            return _label(match.group(1)) if match else None
    except (OSError, ValueError, TypeError):
        pass
    return None


def _trusted_smi():
    """Never use PATH, cwd, environment-derived Program Files or SystemRoot."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            api = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW
            api.argtypes = [wintypes.LPWSTR, wintypes.UINT]
            api.restype = wintypes.UINT
            buf = ctypes.create_unicode_buffer(32768)
            length = api(buf, len(buf))
            if not (0 < length < len(buf)):
                return None
            folder = Path(buf.value)
            if not folder.is_absolute():
                return None
            exe = folder / "nvidia-smi.exe"
            for part in (exe, folder):
                if part.lstat().st_file_attributes & 0x400:
                    return None
            return exe if exe.is_file() else None
        if not sys.platform.startswith("linux"):
            return None
        initial = Path("/usr/bin/nvidia-smi")
        exe = initial.resolve(strict=True)
        for part in (exe, *exe.parents):
            st = part.stat()
            if st.st_uid != 0 or st.st_mode & 0o022:
                return None
        return exe if stat.S_ISREG(exe.stat().st_mode) and os.access(exe, os.X_OK) else None
    except (AttributeError, OSError, RuntimeError, ValueError):
        return None


def _smi_output(exe):
    """Read no more than 4 KiB, discard stderr, bound wall-clock and clean up."""
    env = {"LC_ALL": "C", "PATH": str(exe.parent)}
    if sys.platform == "win32":
        env.update(SystemRoot=str(exe.parent.parent), WINDIR=str(exe.parent.parent))
    packet = []
    with subprocess.Popen(
        [
            str(exe),
            "--id=0",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ],
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=str(exe.parent),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:

        def read():
            try:
                packet.append(proc.stdout.read(4097))
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            return None
        reader.join(0.2)
        return packet[0] if proc.returncode == 0 and packet and len(packet[0]) <= 4096 else None


def _windows_display_names():
    """OS display inventory only. Never inspect/export GPU device IDs or registry keys."""
    if sys.platform != "win32":
        return ()
    try:
        import ctypes
        from ctypes import wintypes as w

        class Display(ctypes.Structure):
            _fields_ = [
                ("cb", w.DWORD),
                ("name", w.WCHAR * 32),
                ("description", w.WCHAR * 128),
                ("flags", w.DWORD),
                ("reserved_id", w.WCHAR * 128),
                ("reserved_key", w.WCHAR * 128),
            ]

        # Restrict DLL lookup to the system directory, never PATH or portable cwd.
        enum = ctypes.WinDLL("user32.dll", winmode=0x800).EnumDisplayDevicesW
        enum.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(Display), w.DWORD]
        enum.restype = w.BOOL
        names = []
        for i in range(32):
            d = Display()
            d.cb = ctypes.sizeof(d)
            if not enum(None, i, ctypes.byref(d), 0):
                break
            name = _label(d.description)
            if name and name not in names and not (d.flags & 8):  # mirroring driver
                names.append(name)
        return tuple(names)
    except (OSError, ValueError, AttributeError):
        return ()


def detect_hardware():
    """Call on a worker; no device initialization, subprocess fallback or model download."""
    cpu = _cpu()
    label = vram = driver = None
    adapters = _windows_display_names()
    exe = _trusted_smi()
    if exe:
        try:
            value = _smi_output(exe)
            if value:
                text = value.decode("utf8").strip()
                values = text.rsplit(",", 2)
                if len(values) == 3:
                    model, raw, version = values
                    version = version.strip()
                    driver = (
                        version
                        if re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}", version)
                        else None
                    )
                else:
                    model, raw = values
                mb = int(raw.strip())
                if (name := _label(model)) and 0 < mb <= 4 * 1024 * 1024:
                    label, vram = name, round(mb / 1024, 2)
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return Hardware(
        cpu.logical,
        cpu.physical,
        cpu.ram_gib,
        label or next(iter(adapters), None),
        vram,
        _cpu_name(),
        adapters,
        driver if label else None,
    )


def resolve(engine, *, available=(), hardware=None, settings=None):
    """Fast routing. 'available' means verified accelerator, never installed DLLs."""
    if settings is None:
        settings = read_settings(current().settings_file)
    perf = settings.get("performance") if isinstance(settings, Mapping) else None
    raw = perf.get(engine) if isinstance(perf, Mapping) else None
    requested = raw.get("mode") if isinstance(raw, Mapping) else None
    if (
        isinstance(requested, str)
        and requested in ("cuda", "directml", "gpu", "cloud")
        and requested not in modes_for(engine)
    ):
        raise PerformanceUnavailable("Requested backend is unsupported for this engine")
    pref = get_preference(engine, settings)
    if engine == "edge":
        return Plan("cloud", 0, "cloud_only")
    hw = hardware if hardware is not None else _cpu()
    logical = max(1, hw.logical)
    cores = min(logical, hw.physical or max(1, logical // 2))
    automatic = max(1, min(4, cores - 1, logical - 1))
    if hw.ram_gib is not None and math.isfinite(hw.ram_gib) and hw.ram_gib < 4:
        automatic = min(automatic, 2)
    threads = min(logical, pref.threads) if pref.threads else automatic
    usable = set(available or ()) & set(modes_for(engine)) & {"cuda", "directml"}
    if pref.mode == "auto":
        for candidate in ("cuda", "directml"):
            if candidate in usable:
                return Plan(candidate, threads, "verified_accelerator")
        return Plan("cpu", threads, "no_verified_accelerator")
    if pref.mode == "cpu":
        return Plan("cpu", threads, "manual_cpu")
    if pref.mode in usable:
        return Plan(pref.mode, threads, "manual_accelerator")
    raise PerformanceUnavailable(
        "Requested accelerator is not verified for this engine: " + pref.mode
    )
