"""Tests for hardware/scanner.py: SystemInfo, HardwareScanner, recommend."""

from __future__ import annotations

import sys
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest

from lindoma.hardware.scanner import (
    HardwareProfile,
    HardwareScanner,
    SystemInfo,
)


class TestHardwareProfileEnum:
    """HardwareProfile enum values."""

    def test_entry_value(self):
        assert HardwareProfile.ENTRY.value == "entry"

    def test_mid_value(self):
        assert HardwareProfile.MID.value == "mid"

    def test_high_value(self):
        assert HardwareProfile.HIGH.value == "high"

    def test_ultra_value(self):
        assert HardwareProfile.ULTRA.value == "ultra"

    def test_all_profiles_iterable(self):
        profiles = list(HardwareProfile)
        assert len(profiles) == 4
        assert HardwareProfile.ENTRY in profiles
        assert HardwareProfile.MID in profiles
        assert HardwareProfile.HIGH in profiles
        assert HardwareProfile.ULTRA in profiles


def test_real_cpu_and_ram_probes() -> None:
    assert HardwareScanner._cpu_cores() >= 1
    assert HardwareScanner._ram_total() >= 0


class TestSystemInfo:
    """SystemInfo dataclass fields and defaults."""

    def test_systeminfo_creation(self):
        info = SystemInfo(
            cpu_name="Intel i7",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=32.0,
            ram_available_gb=16.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=24.0,
            gpu_available=True,
            os_name="Windows",
            os_version="11",
            internet_available=True,
            internet_latency_ms=15.0,
        )
        assert info.cpu_name == "Intel i7"
        assert info.cpu_cores == 8
        assert info.cpu_threads == 16
        assert info.cpu_mhz == 3500.0
        assert info.ram_total_gb == 32.0
        assert info.ram_available_gb == 16.0
        assert info.gpu_name == "NVIDIA GeForce RTX"
        assert info.gpu_vram_gb == 24.0
        assert info.gpu_available is True
        assert info.os_name == "Windows"
        assert info.internet_available is True
        assert info.internet_latency_ms == 15.0

    def test_minimal_systeminfo(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=1,
            cpu_threads=1,
            cpu_mhz=0.0,
            ram_total_gb=0.0,
            ram_available_gb=0.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Linux",
            os_version="",
            internet_available=False,
            internet_latency_ms=None,
        )
        assert info.cpu_cores == 1
        assert info.cpu_threads == 1
        assert info.gpu_available is False
        assert info.internet_latency_ms is None

    def test_systeminfo_is_dataclass(self):
        import dataclasses

        assert dataclasses.is_dataclass(SystemInfo)

    def test_systeminfo_fields_count(self):
        import dataclasses

        fields = dataclasses.fields(SystemInfo)
        assert len(fields) == 13


def _info(**changes: object) -> SystemInfo:
    base = SystemInfo(
        cpu_name="CPU",
        cpu_cores=4,
        cpu_threads=8,
        cpu_mhz=3000.0,
        ram_total_gb=8.0,
        ram_available_gb=4.0,
        gpu_name="GPU",
        gpu_vram_gb=0.0,
        gpu_available=False,
        os_name="Windows",
        os_version="",
        internet_available=True,
        internet_latency_ms=None,
    )
    return replace(base, **changes)


@pytest.mark.parametrize(
    ("ram", "cores", "vram", "expected"),
    [
        # vram None: no GPU
        (0.0, 1, None, HardwareProfile.ENTRY),
        (2.0, 4, None, HardwareProfile.ENTRY),
        (3.0, 4, 4.0, HardwareProfile.ENTRY),
        (3.9, 2, None, HardwareProfile.ENTRY),
        (4.0, 2, None, HardwareProfile.MID),
        (4.0, 4, None, HardwareProfile.MID),
        (6.0, 4, None, HardwareProfile.MID),
        (7.0, 4, 1.9, HardwareProfile.MID),
        (7.0, 8, 4.0, HardwareProfile.MID),
        (7.9, 4, None, HardwareProfile.MID),
        (7.9, 8, 4.0, HardwareProfile.MID),
        (8.0, 4, None, HardwareProfile.HIGH),
        (16.0, 4, 1.0, HardwareProfile.HIGH),
        (16.0, 6, 4.0, HardwareProfile.HIGH),
        (16.0, 7, 4.0, HardwareProfile.HIGH),
        (16.0, 8, None, HardwareProfile.HIGH),
        (16.0, 8, 1.9, HardwareProfile.HIGH),
        (32.0, 16, None, HardwareProfile.HIGH),
        (16.0, 8, 2.0, HardwareProfile.ULTRA),
        (32.0, 16, 24.0, HardwareProfile.ULTRA),
    ],
)
def test_recommend(ram: float, cores: int, vram: float | None, expected: HardwareProfile) -> None:
    info = _info(
        ram_total_gb=ram,
        cpu_cores=cores,
        gpu_vram_gb=vram or 0.0,
        gpu_available=vram is not None,
    )
    assert HardwareScanner.recommend(info) == expected


class TestGetEngineRecommendations:
    """Recommendations dict for each profile."""

    @pytest.mark.parametrize("profile", list(HardwareProfile))
    def test_returns_list(self, profile):
        recs = HardwareScanner.get_engine_recommendations(profile)
        assert isinstance(recs, list)

    @pytest.mark.parametrize("profile", list(HardwareProfile))
    def test_each_entry_has_required_keys(self, profile):
        recs = HardwareScanner.get_engine_recommendations(profile)
        for entry in recs:
            assert "engine" in entry
            assert "reason" in entry
            assert "required" in entry
            assert isinstance(entry["required"], bool)

    def test_entry_recommends_edge_only(self):
        recs = HardwareScanner.get_engine_recommendations(HardwareProfile.ENTRY)
        engines = {r["engine"] for r in recs}
        assert "edge" in engines
        assert "piper" in engines
        assert len(recs) == 2

    def test_mid_recommends_edge_plus_piper(self):
        recs = HardwareScanner.get_engine_recommendations(HardwareProfile.MID)
        engines = {r["engine"] for r in recs}
        assert "edge" in engines
        assert "piper" in engines
        assert "kokoro" in engines
        assert len(recs) == 3

    def test_high_recommends_edge_plus_piper_plus_kokoro(self):
        recs = HardwareScanner.get_engine_recommendations(HardwareProfile.HIGH)
        engines = {r["engine"] for r in recs}
        assert "edge" in engines
        assert "piper" in engines
        assert "kokoro" in engines
        assert len(recs) == 3

    def test_ultra_recommends_all(self):
        recs = HardwareScanner.get_engine_recommendations(HardwareProfile.ULTRA)
        engines = {r["engine"] for r in recs}
        assert "edge" in engines
        assert "piper" in engines
        assert "kokoro" in engines
        assert len(recs) == 3

    def test_edge_required_for_all(self):
        for profile in HardwareProfile:
            recs = HardwareScanner.get_engine_recommendations(profile)
            edge = [r for r in recs if r["engine"] == "edge"]
            assert len(edge) == 1
            assert edge[0]["required"] is True

    def test_kokoro_required_only_for_ultra(self):
        for profile in HardwareProfile:
            recs = HardwareScanner.get_engine_recommendations(profile)
            kokoro = [r for r in recs if r["engine"] == "kokoro"]
            if profile == HardwareProfile.ULTRA:
                assert len(kokoro) == 1
                assert kokoro[0]["required"] is True
            else:
                assert len(kokoro) == 0 or kokoro[0]["required"] is False


class TestGetSystemInfoDisplay:
    """Formatted system info display string."""

    def test_display_with_gpu(self) -> None:
        info = _info(
            cpu_name="Intel i7-13600KF",
            cpu_cores=14,
            cpu_threads=20,
            ram_total_gb=32.0,
            gpu_name="NVIDIA GeForce RTX 4090",
            gpu_vram_gb=24.0,
            gpu_available=True,
            os_version="11",
        )
        display = HardwareScanner.get_system_info_display(info)
        for part in ("Intel i7-13600KF", "14", "20", "32.0GB", "24.0GB", "Windows"):
            assert part in display
        assert "NVIDIA GeForce RTX 4090" in display

    def test_display_without_gpu(self) -> None:
        info = _info(gpu_name="No GPU", ram_total_gb=4.0)
        display = HardwareScanner.get_system_info_display(info)
        assert "GPU: Нет" in display
        assert "4.0GB" in display

    def test_display_has_newlines(self) -> None:
        display = HardwareScanner.get_system_info_display(_info(gpu_available=True))
        assert len(display.split("\n")) >= 5

    def test_display_no_crash_with_zero_latency(self) -> None:
        info = _info(cpu_mhz=0.0, ram_total_gb=0.0, internet_latency_ms=0.0)
        display = HardwareScanner.get_system_info_display(info)
        assert isinstance(display, str)
        assert len(display) > 0


def _scan(cores: int, ram: float, vram: float, *, gpu: bool) -> SystemInfo:
    probes = {
        "_cpu_name": "Test CPU",
        "_cpu_cores": cores,
        "_cpu_threads": cores * 2,
        "_cpu_mhz": 3000.0,
        "_ram_total": ram,
        "_ram_available": ram / 2,
        "_gpu_name": "Test GPU",
        "_gpu_vram": vram,
        "_gpu_available": gpu,
    }
    mocks = {name: MagicMock(return_value=value) for name, value in probes.items()}
    with patch.multiple(HardwareScanner, **mocks):
        return HardwareScanner.scan()


class TestScanMethod:
    """Full scan() with mocked probes."""

    def test_scan_returns_systeminfo(self) -> None:
        info = _scan(8, 16.0, 8.0, gpu=True)
        assert isinstance(info, SystemInfo)
        assert info.cpu_name == "Test CPU"
        assert info.cpu_cores == 8
        assert info.gpu_available is True

    def test_scan_with_realistic_low_end(self) -> None:
        info = _scan(4, 8.0, 0.0, gpu=False)
        assert info.gpu_available is False
        assert info.ram_total_gb == 8.0
        assert info.internet_available is None
        assert info.internet_latency_ms is None

    def test_scan_recommends_correctly(self) -> None:
        """scan() → recommend() pipeline works end-to-end."""
        info = _scan(8, 32.0, 24.0, gpu=True)
        assert HardwareScanner.recommend(info) == HardwareProfile.ULTRA
