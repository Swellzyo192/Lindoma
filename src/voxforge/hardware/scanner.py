"""Hardware profiler — scans system and recommends TTS engines."""

from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import dataclass
from enum import Enum
from typing import Optional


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
    internet_latency_ms: Optional[float]


class HardwareScanner:
    """Scan system hardware and recommend TTS engines."""

    @staticmethod
    def scan() -> SystemInfo:
        """Perform full hardware scan."""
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
            internet_available=HardwareScanner._check_internet(),
            internet_latency_ms=HardwareScanner._ping_latency(),
        )

    @staticmethod
    def _cpu_name() -> str:
        try:
            if platform.system() == "Windows":
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_Processor | Select-Object -ExpandProperty Name"],
                    capture_output=True, text=True, timeout=5
                )
                return result.stdout.strip() if result.returncode == 0 else "Unknown CPU"
        except Exception:
            pass
        return platform.processor() or "Unknown"

    @staticmethod
    def _cpu_cores() -> int:
        try:
            return os.cpu_count() or 1
        except Exception:
            return 1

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

    @staticmethod
    def _gpu_name() -> str:
        try:
            if platform.system() == "Windows":
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name"],
                    capture_output=True, text=True, timeout=5
                )
                name = result.stdout.strip()
                if name:
                    # Extract GPU model (e.g., "NVIDIA GeForce RTX 4090")
                    parts = name.split()
                    if len(parts) >= 3:
                        return " ".join(parts[:3])
                    return name
        except Exception:
            pass
        return "No GPU"

    @staticmethod
    def _gpu_vram() -> float:
        try:
            if platform.system() == "Windows":
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty AdapterRAM"],
                    capture_output=True, text=True, timeout=5
                )
                vram_bytes = int(result.stdout.strip()) if result.returncode == 0 else 0
                return round(vram_bytes / (1024**3), 1) if vram_bytes > 0 else 0.0
        except Exception:
            pass
        return 0.0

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
    def _ping_latency() -> Optional[float]:
        try:
            result = subprocess.run(
                ["ping", "-n", "1", "-w", "2000", "8.8.8.8"],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                # Parse "time=XXms" from output
                import re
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
    def get_engine_recommendations(profile: HardwareProfile) -> list[dict]:
        """Get engine recommendations for a hardware profile."""
        recommendations = {
            HardwareProfile.ENTRY: [
                {"engine": "edge", "reason": "Облачная генерация, 0% CPU", "required": True},
                {"engine": "piper", "reason": "Легкий (1-3% CPU), но требует скачивания", "required": False},
            ],
            HardwareProfile.MID: [
                {"engine": "edge", "reason": "Бесплатно, 1500+ голосов", "required": True},
                {"engine": "piper", "reason": "Оффлайн, 178 голосов, легкий", "required": True},
                {"engine": "kokoro", "reason": "Требует 8GB+ RAM", "required": False},
            ],
            HardwareProfile.HIGH: [
                {"engine": "edge", "reason": "Бесплатно, 1500+ голосов", "required": True},
                {"engine": "piper", "reason": "Оффлайн, 178 голосов", "required": True},
                {"engine": "kokoro", "reason": "Работает на CPU, 54 голоса", "required": False},
            ],
            HardwareProfile.ULTRA: [
                {"engine": "edge", "reason": "Бесплатно, 1500+ голосов", "required": True},
                {"engine": "piper", "reason": "Оффлайн, 178 голосов", "required": True},
                {"engine": "kokoro", "reason": "Оптимально с GPU, 54 голоса", "required": True},
            ],
        }
        return recommendations.get(profile, recommendations[HardwareProfile.MID])

    @staticmethod
    def get_system_info_display(info: SystemInfo) -> str:
        """Get formatted system info for display."""
        lines = [
            f"CPU: {info.cpu_name}",
            f"  Ядра: {info.cpu_cores} / Потоки: {info.cpu_threads}",
            f"RAM: {info.ram_total_gb}GB (свободно: {info.ram_available_gb}GB)",
            f"GPU: {info.gpu_name} ({info.gpu_vram_gb}GB VRAM)" if info.gpu_available else "GPU: Нет",
            f"OS: {info.os_name} {info.os_version}",
            f"Интернет: {'✓' if info.internet_available else '✗'}"
            f" ({info.internet_latency_ms:.0f}ms)" if info.internet_latency_ms else "",
        ]
        return "\n".join(lines)
