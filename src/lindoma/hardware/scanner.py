"""Hardware profiler - scans system and recommends TTS engines.

Step 8: the profiler MEASURES instead of guessing. :func:`calibrate`
synthesises a fixed test phrase through each engine and records the real
wall-time / RTF, peak RSS (psutil) and latency, persisting them to
``~/.config/lindoma/calibration.json``. :func:`recommend_engine` then picks
the default engine from those measurements (Piper when its RTF is acceptable,
otherwise Edge) and returns the choice with a justification. The fabricated
engine-load numbers that used to live in ``get_engine_recommendations()``
("0% CPU", "1-3% CPU", "1500+ voices", "178 voices", "8GB+ RAM", "54 voices")
are gone; reasons are either neutral or cite the real calibration figures.
"""

from __future__ import annotations

import io
import json
import math
import os
import platform
import re
import subprocess
import threading
import time
import wave
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Protocol, TYPE_CHECKING, cast

if TYPE_CHECKING:
    from lindoma.hardware.performance import Hardware

from lindoma.user_paths import UserDataPaths

try:
    import psutil
except ImportError:  # pragma: no cover — psutil is a declared dependency
    psutil = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Calibration constants (step 8)
# ---------------------------------------------------------------------------

#: Fixed test phrase synthesised by every engine during calibration. Chosen so
#: the produced audio is a few seconds long — long enough to measure RTF and
#: peak RSS reliably, short enough to keep calibration fast.
CALIBRATION_PHRASE = "Проверка связи. Раз, два, три — микрофон на столе."

#: Piper voice used for calibration (matches the simple-mode default voice).
CALIBRATION_PIPER_VOICE = "ru_RU-irina-medium"
#: Edge voice used for calibration.
CALIBRATION_EDGE_VOICE = "ru-RU-SvetlanaNeural"

#: Real-time factor threshold. RTF = synthesis wall-time / audio duration.
#: RTF <= 1.0 means the engine synthesises at least as fast as real time, so
#: it can keep up with a live chat; above that it falls behind and Edge wins.
RTF_GOOD = 1.0

#: Where calibration results are persisted. LAZY: current() per call,
#: module import does not fix the path and creates no directories.
def calibration_path() -> Path:
    from lindoma.user_paths import current
    return current().calibration_file


class HardwareProfile(Enum):
    ENTRY = "entry"         # Low-end: only cloud TTS
    MID = "mid"             # Mid-range: cloud + Piper
    HIGH = "high"           # High-end: + Kokoro
    ULTRA = "ultra"         # High-end + GPU: + Bark/Coqui


@dataclass
class SystemInfo:
    cpu_name: str
    cpu_cores: int
    cpu_threads: int
    cpu_mhz: float
    ram_total_gb: float
    ram_available_gb: float
    gpu_name: str
    gpu_vram_gb: float
    gpu_available: bool
    os_name: str
    os_version: str
    internet_available: bool
    internet_latency_ms: float | None


_MAX_CALIBRATION_BYTES = 128 * 1024


def _calibration_number(data: Mapping[object, object], key: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if (type(value) is not int and type(value) is not float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid calibration measurement")
    return float(value)


def _calibration_text(data: Mapping[object, object], key: str, default: str = "", *,
                      max_length: int = 4096) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or len(value) > max_length:
        raise ValueError("Invalid calibration text")
    return value


@dataclass
class EngineMeasurement:
    """One engine's real measured performance from :func:`calibrate`."""

    engine: str
    voice_id: str
    ok: bool
    wall_time_s: float | None = None
    audio_duration_s: float | None = None
    rtf: float | None = None
    peak_rss_mb: float | None = None
    latency_ms: float | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: object) -> EngineMeasurement:
        if not isinstance(data, dict):
            raise ValueError("Invalid calibration measurement")
        # A checked dictionary can be viewed through a read-only mapping of
        # arbitrary Python objects. Its individual fields are validated below.
        fields = cast(Mapping[object, object], data)
        ok = fields.get("ok", False)
        if type(ok) is not bool:
            raise ValueError("Invalid calibration measurement")
        return cls(
            engine=_calibration_text(fields, "engine", max_length=128),
            voice_id=_calibration_text(fields, "voice_id", max_length=512),
            ok=ok,
            wall_time_s=_calibration_number(fields, "wall_time_s"),
            audio_duration_s=_calibration_number(fields, "audio_duration_s"),
            rtf=_calibration_number(fields, "rtf"),
            peak_rss_mb=_calibration_number(fields, "peak_rss_mb"),
            latency_ms=_calibration_number(fields, "latency_ms"),
            error=None if fields.get("error") is None else _calibration_text(fields, "error"),
        )


@dataclass
class Calibration:
    """Full calibration result: per-engine measurements + the recommendation."""

    timestamp: str
    phrase: str
    measurements: dict[str, EngineMeasurement] = field(default_factory=dict)
    recommended_engine: str = "piper"
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "timestamp": self.timestamp,
            "phrase": self.phrase,
            "measurements": {k: m.to_dict() for k, m in self.measurements.items()},
            "recommended_engine": self.recommended_engine,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: object) -> Calibration:
        if not isinstance(data, dict):
            raise ValueError("Invalid calibration")
        fields = cast(Mapping[object, object], data)
        raw_rows = fields.get("measurements", {})
        if not isinstance(raw_rows, dict):
            raise ValueError("Invalid calibration measurements")
        rows = cast(Mapping[object, object], raw_rows)
        if (len(rows) > 32
                or any(not isinstance(name, str) or not 1 <= len(name) <= 128 for name in rows)):
            raise ValueError("Invalid calibration measurements")
        # The complete key set was checked immediately above.
        measurements = {cast(str, name): EngineMeasurement.from_dict(m) for name, m in rows.items()}
        return cls(
            timestamp=_calibration_text(fields, "timestamp", max_length=128),
            phrase=_calibration_text(fields, "phrase", CALIBRATION_PHRASE),
            measurements=measurements,
            recommended_engine=_calibration_text(fields, "recommended_engine", "piper", max_length=128),
            reason=_calibration_text(fields, "reason"),
        )


class HardwareScanner:
    """Scan system hardware and recommend TTS engines."""

    @staticmethod
    def scan(*, network_probe: bool = False) -> SystemInfo:
        """Perform full hardware scan."""
        from lindoma.core.privacy import offline_enabled
        probe = network_probe is True and not offline_enabled()
        return SystemInfo(
            cpu_name=HardwareScanner._cpu_name(),
            cpu_cores=HardwareScanner._cpu_cores(),
            cpu_threads=HardwareScanner._cpu_threads(),
            cpu_mhz=HardwareScanner._cpu_mhz(),
            ram_total_gb=HardwareScanner._ram_total(),
            ram_available_gb=HardwareScanner._ram_available(),
            gpu_name=HardwareScanner._gpu_name(),
            gpu_vram_gb=HardwareScanner._gpu_vram(),
            gpu_available=HardwareScanner._gpu_available(),
            os_name=platform.system(),
            os_version=platform.version(),
            internet_available=HardwareScanner._check_internet() if probe else False,
            internet_latency_ms=HardwareScanner._ping_latency() if probe else None,
        )

    @staticmethod
    def _cpu_name() -> str:
        from lindoma.hardware.performance import _cpu_name
        return _cpu_name() or "Unknown CPU"

    @staticmethod
    def _cpu_cores() -> int:
        from lindoma.hardware.performance import _cpu
        cpu = _cpu()
        return cpu.physical or cpu.logical

    @staticmethod
    def _cpu_threads() -> int:
        try:
            import psutil
            return psutil.cpu_count(logical=True) or os.cpu_count() or 1
        except Exception:
            return os.cpu_count() or 1

    @staticmethod
    def _cpu_mhz() -> float:
        try:
            import psutil
            freq = psutil.cpu_freq()
            return float(freq.current) if freq else 0.0
        except Exception:
            return 0.0

    @staticmethod
    def _ram_total() -> float:
        try:
            import psutil
            total = psutil.virtual_memory().total
            return round(total / (1024**3), 1)
        except Exception:
            return 0.0

    @staticmethod
    def _ram_available() -> float:
        try:
            import psutil
            available = psutil.virtual_memory().available
            return round(available / (1024**3), 1)
        except Exception:
            return 0.0

    _local_inventory = threading.local()

    @staticmethod
    def _inventory() -> Hardware:
        # Legacy scan calls three accessor methods; share exactly one local
        # GPU query per thread/scan rather than launching a subprocess three times.
        from lindoma.hardware.performance import detect_hardware
        memo = HardwareScanner._local_inventory
        if not hasattr(memo, "value") or time.monotonic() - memo.time > 2:
            memo.value = detect_hardware()
            memo.time = time.monotonic()
        return memo.value

    @staticmethod
    def _gpu_name() -> str:
        return HardwareScanner._inventory().gpu_label or "GPU unknown"

    @staticmethod
    def _gpu_vram() -> float:
        return HardwareScanner._inventory().vram_gib or 0.0

    @staticmethod
    def _gpu_available() -> bool:
        return HardwareScanner._gpu_vram() > 0

    @staticmethod
    def _check_internet() -> bool:
        try:
            import urllib.request
            urllib.request.urlopen("https://www.google.com", timeout=5)
            return True
        except Exception:
            return False

    @staticmethod
    def _ping_latency() -> float | None:
        try:
            result = subprocess.run(
                ["ping", "-n", "1", "-w", "2000", "8.8.8.8"],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                # Parse "time=XXms" from output
                match = re.search(r"time=(\d+)", result.stdout)
                if match:
                    return float(match.group(1))
        except Exception:
            pass
        return None

    @staticmethod
    def recommend(info: SystemInfo) -> HardwareProfile:
        """Recommend hardware profile based on system specs."""
        # Check GPU first (Kokoro needs it)
        has_gpu = info.gpu_available and info.gpu_vram_gb >= 2
        ram = info.ram_total_gb
        cores = info.cpu_cores

        if has_gpu and ram >= 16 and cores >= 8:
            return HardwareProfile.ULTRA
        elif ram >= 8 and cores >= 4:
            return HardwareProfile.HIGH
        elif ram >= 4:
            return HardwareProfile.MID
        else:
            return HardwareProfile.ENTRY

    @staticmethod
    def get_engine_recommendations(
        profile: HardwareProfile,
        calibration: Calibration | None = None,
    ) -> list[dict]:
        """Get engine recommendations for a hardware profile.

        Step 8: no fabricated engine-load numbers. Reasons are neutral, or —
        when a ``calibration`` is supplied — cite the REAL measured RTF / peak
        RSS for that engine.
        """

        def _reason(engine: str, neutral: str) -> str:
            if calibration is None:
                return neutral
            m = calibration.measurements.get(engine)
            if m and m.ok and m.rtf is not None and m.peak_rss_mb is not None:
                return f"замер: RTF {m.rtf:.2f}, пик RSS {m.peak_rss_mb:.0f} МБ"
            if m and not m.ok:
                return f"замер не удался: {m.error or 'неизвестно'}"
            return neutral

        edge_neutral = "облачный движок, требует сеть"
        piper_neutral = "локальный движок, работает офлайн"
        kokoro_neutral = "локальный движок, требователен к RAM"

        def _entry(engine: str, neutral: str, required: bool) -> dict:
            return {"engine": engine, "reason": _reason(engine, neutral), "required": required}

        table = {
            HardwareProfile.ENTRY: [
                _entry("edge", edge_neutral, True),
                _entry("piper", piper_neutral, False),
            ],
            HardwareProfile.MID: [
                _entry("edge", edge_neutral, True),
                _entry("piper", piper_neutral, True),
                _entry("kokoro", kokoro_neutral, False),
            ],
            HardwareProfile.HIGH: [
                _entry("edge", edge_neutral, True),
                _entry("piper", piper_neutral, True),
                _entry("kokoro", kokoro_neutral, False),
            ],
            HardwareProfile.ULTRA: [
                _entry("edge", edge_neutral, True),
                _entry("piper", piper_neutral, True),
                _entry("kokoro", kokoro_neutral, True),
            ],
        }
        return table.get(profile, table[HardwareProfile.MID])

    @staticmethod
    def get_system_info_display(info: SystemInfo) -> str:
        """Get formatted system info for display."""
        lines = [
            f"CPU: {info.cpu_name}",
            f"  Ядра: {info.cpu_cores} / Потоки: {info.cpu_threads}",
            f"RAM: {info.ram_total_gb}GB (свободно: {info.ram_available_gb}GB)",
            (f"GPU: {info.gpu_name} ({info.gpu_vram_gb}GB VRAM)"
             if info.gpu_available else "GPU: Нет"),
            f"OS: {info.os_name} {info.os_version}",
            f"Интернет: {'✓' if info.internet_available else '✗'}"
            f" ({info.internet_latency_ms:.0f}ms)" if info.internet_latency_ms else "",
        ]
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Audio duration helpers (step 8)
# ---------------------------------------------------------------------------


def _audio_duration_seconds(data: bytes) -> float | None:
    """Return the duration of an audio blob in seconds, or None.

    Both engine ``speak()`` methods return 16-bit PCM WAV, so :mod:`wave`
    handles the normal case. soundfile (MP3/OGG/FLAC via libsndfile) and an
    MP3 frame-walk estimate are kept as fallbacks for other inputs.
    """
    if not data:
        return None
    # WAV (the normal case — both engines return WAV)
    try:
        with wave.open(io.BytesIO(data)) as w:
            framerate = w.getframerate()
            if framerate:
                return w.getnframes() / framerate
    except Exception:
        pass
    # soundfile (MP3/OGG/FLAC via libsndfile)
    try:
        import soundfile as sf

        info = sf.info(io.BytesIO(data))
        if info.duration and info.duration > 0:
            return float(info.duration)
    except Exception:
        pass
    # MP3 frame-walk estimate (fallback)
    return _mp3_duration_estimate(data)


def _mp3_duration_estimate(data: bytes) -> float | None:
    """Approximate MP3 duration by walking MPEG frame headers."""
    bitrate_table = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    sample_rate_table = [44100, 48000, 32000, 0]
    i = 0
    n = len(data)
    total = 0.0
    found = False
    while i < n - 4:
        if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
            version = (data[i + 1] >> 3) & 0x03  # 0=MPEG1, 2=MPEG2, 3=MPEG2.5
            layer = (data[i + 1] >> 1) & 0x03  # 1=Layer III
            bitrate_idx = (data[i + 2] >> 4) & 0x0F
            sample_rate_idx = (data[i + 2] >> 2) & 0x03
            padding = (data[i + 2] >> 1) & 0x01
            if layer == 1 and bitrate_idx not in (0, 15) and sample_rate_idx != 3:
                bitrate = bitrate_table[bitrate_idx] * 1000
                sample_rate = sample_rate_table[sample_rate_idx]
                samples_per_frame = 1152 if version == 0 else 576
                frame_len = samples_per_frame // 8 * bitrate // sample_rate + padding
                if frame_len <= 0:
                    i += 1
                    continue
                total += samples_per_frame / sample_rate
                found = True
                i += frame_len
                continue
        i += 1
    return total if found else None


# ---------------------------------------------------------------------------
# Calibration (step 8) — measure, don't guess
# ---------------------------------------------------------------------------


class _CalibrationEngine(Protocol):
    """Blocking synthesis used by calibration, including injected test engines."""

    def speak(self, text: str, voice_id: str) -> bytes: ...


class _MemoryInfo(Protocol):
    @property
    def rss(self) -> int: ...


class _MemoryProcess(Protocol):
    def memory_info(self) -> _MemoryInfo: ...


def _measure_engine(
    name: str,
    engine: _CalibrationEngine,
    voice_id: str,
    phrase: str,
    ensure: bool = False,
) -> EngineMeasurement:
    """Synthesise ``phrase`` with ``engine`` and measure the real performance.

    Records wall-time, audio duration, RTF, peak process RSS (sampled with
    psutil while synthesis runs) and latency (time to first audio — for these
    blocking engines that equals the synthesis wall-time).
    """
    if ensure and hasattr(engine, "ensure_voice"):
        try:
            # Provisioning is optional and separate from blocking synthesis.
            # Narrow the dynamically supplied capability before calling it.
            ensure_voice: object = getattr(engine, "ensure_voice")
            if not callable(ensure_voice):
                raise TypeError(f"'{type(ensure_voice).__name__}' object is not callable")
            ensure_voice(voice_id)
        except Exception as exc:  # noqa: BLE001 — surfaced via .error
            return EngineMeasurement(
                engine=name, voice_id=voice_id, ok=False, error=f"ensure_voice: {exc}"
            )

    proc = psutil.Process() if psutil is not None else None
    samples: list[int] = []
    stop = threading.Event()

    def _sampler(p: _MemoryProcess) -> None:
        while not stop.is_set():
            try:
                samples.append(p.memory_info().rss)
            except Exception:
                pass
            time.sleep(0.002)

    sampler_thread: threading.Thread | None = None
    if proc is not None:
        sampler_thread = threading.Thread(target=_sampler, args=(proc,), daemon=True)
        sampler_thread.start()

    t0 = time.perf_counter()
    try:
        wav = engine.speak(phrase, voice_id)
    except Exception as exc:  # noqa: BLE001 — surfaced via .error
        t1 = time.perf_counter()
        stop.set()
        if sampler_thread is not None:
            sampler_thread.join(timeout=1.0)
        return EngineMeasurement(
            engine=name, voice_id=voice_id, ok=False, wall_time_s=t1 - t0, error=str(exc)
        )
    t1 = time.perf_counter()
    stop.set()
    if sampler_thread is not None:
        sampler_thread.join(timeout=1.0)

    wall = t1 - t0
    duration = _audio_duration_seconds(wav)
    rtf = (wall / duration) if duration else None
    if samples:
        peak_mb = max(samples) / (1024 * 1024)
    elif proc is not None:
        peak_mb = proc.memory_info().rss / (1024 * 1024)
    else:
        peak_mb = None

    return EngineMeasurement(
        engine=name,
        voice_id=voice_id,
        ok=True,
        wall_time_s=wall,
        audio_duration_s=duration,
        rtf=rtf,
        peak_rss_mb=peak_mb,
        latency_ms=wall * 1000.0,
        error=None,
    )


def _build_calibrate_engines(internet: bool | None = None) -> dict[str, _CalibrationEngine]:
    """Build the default engines for calibration.

    Piper is always included (local). Edge requires explicit Internet opt-in.
    """
    engines: dict[str, _CalibrationEngine] = {}
    from lindoma.tts.piper_engine import PiperEngine

    engines["piper"] = PiperEngine()
    from lindoma.core.privacy import offline_enabled
    if internet is True and not offline_enabled():
        from lindoma.tts.edge_engine import EdgeTTSEngine

        engines["edge"] = EdgeTTSEngine()
    return engines


def calibrate(
    engines: Mapping[str, _CalibrationEngine] | None = None,
    phrase: str = CALIBRATION_PHRASE,
    path: Path | str | None = None,
    save: bool = True,
    internet: bool | None = None,
) -> Calibration:
    """Measure every engine on a fixed phrase and persist the real numbers.

    ``engines`` maps engine name -> engine object (inject fakes in tests). When
    omitted, installed Piper is measured without downloading a voice.
    Explicit internet=True permits model installation and Edge calibration. Results are
    written to ``path`` as JSON unless ``save=False``.
    """
    path = Path(path) if path is not None else calibration_path()
    provided_engines = engines is not None
    if engines is None:
        engines = _build_calibrate_engines(internet)

    measurements: dict[str, EngineMeasurement] = {}
    if "piper" in engines:
        measurements["piper"] = _measure_engine(
            "piper", engines["piper"], CALIBRATION_PIPER_VOICE, phrase,
            ensure=provided_engines or internet is True
        )
    if "edge" in engines:
        measurements["edge"] = _measure_engine(
            "edge", engines["edge"], CALIBRATION_EDGE_VOICE, phrase, ensure=False
        )

    calibration = Calibration(
        timestamp=datetime.now(UTC).isoformat(),
        phrase=phrase,
        measurements=measurements,
    )
    calibration.recommended_engine, calibration.reason = recommend_engine(calibration)
    if save:
        save_calibration(calibration, path)
    return calibration


def recommend_engine(calibration: Calibration) -> tuple[str, str]:
    """Pick the default engine from calibration measurements.

    Piper wins when it was measured OK and its RTF is acceptable (<= RTF_GOOD,
    i.e. it synthesises at least as fast as real time). Otherwise Edge wins if
    it was measured OK. Falls back to Piper when nothing succeeded. Returns
    ``(engine, reason)``.
    """
    piper = calibration.measurements.get("piper")
    edge = calibration.measurements.get("edge")

    piper_ok = bool(piper and piper.ok)
    piper_rtf = piper.rtf if piper else None
    edge_ok = bool(edge and edge.ok)
    edge_rtf = edge.rtf if edge else None

    if piper_ok and piper_rtf is not None and piper_rtf <= RTF_GOOD:
        return (
            "piper",
            f"Piper RTF {piper_rtf:.2f} ≤ {RTF_GOOD:.1f} — синтез не медленнее "
            "реального времени, работает офлайн",
        )
    if edge_ok and edge_rtf is not None:
        piper_note = (
            f"Piper RTF {piper_rtf:.2f}" if piper_rtf is not None else "Piper не замерен"
        )
        verdict = "превышает" if piper_rtf is not None else "не подтвердил"
        return (
            "edge",
            f"Edge RTF {edge_rtf:.2f} — {piper_note} {verdict} порог {RTF_GOOD:.1f}",
        )
    if piper_ok:
        return "piper", "Piper доступен, RTF не замерен — дефолт по офлайну"
    return "piper", "Ни один движок не дал удачного замера — дефолт Piper"


def current_recommendation() -> tuple[str, str]:
    """Recommendation from the on-disk calibration, or an offline default.

    Used by the simple-mode GUI so it never blocks on synthesis at startup.
    """
    calibration = load_calibration()
    if calibration is None:
        return ("piper", "нет замеров — нажмите «Калибровать»")
    return recommend_engine(calibration)


def save_calibration(calibration: Calibration, path: Path | str | None = None) -> Path:
    """Write a calibration to ``path`` as JSON; returns the path written."""
    path = Path(path) if path is not None else calibration_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(calibration.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_calibration(path: Path | str | None = None) -> Calibration | None:
    """Load a calibration from ``path``; returns None when absent/unreadable."""
    path = Path(path) if path is not None else calibration_path()
    if not path.is_file():
        return None
    try:
        with path.open("rb") as stream:
            body = stream.read(_MAX_CALIBRATION_BYTES + 1)
        if len(body) > _MAX_CALIBRATION_BYTES:
            return None
        return Calibration.from_dict(json.loads(body.decode("utf-8")))
    except Exception:
        return None
