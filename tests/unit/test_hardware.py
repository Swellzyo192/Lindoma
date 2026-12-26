"""Tests for hardware/scanner.py: SystemInfo, HardwareScanner, recommend."""

import sys
from unittest.mock import MagicMock, patch

import pytest

from lindoma.hardware.scanner import (
    HardwareProfile,
    HardwareScanner,
    SystemInfo,
)

# ── HardwareProfile enum ────────────────────────────────────────────────────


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


# ── SystemInfo dataclass ────────────────────────────────────────────────────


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


# ── recommend() logic ───────────────────────────────────────────────────────


class TestRecommendEntry:
    """ENTRY: low RAM or no GPU with low RAM."""

    def test_very_low_ram(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=4,
            cpu_mhz=1000.0,
            ram_total_gb=2.0,
            ram_available_gb=1.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ENTRY

    def test_low_ram_with_gpu(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=4,
            cpu_mhz=1000.0,
            ram_total_gb=3.0,
            ram_available_gb=1.5,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=4.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ENTRY


class TestRecommendMid:
    """MID: RAM >= 4GB but < 8GB."""

    def test_mid_exactly_four_gb(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=4,
            cpu_mhz=1000.0,
            ram_total_gb=4.0,
            ram_available_gb=2.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID

    def test_mid_six_gb(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=4,
            cpu_mhz=1000.0,
            ram_total_gb=6.0,
            ram_available_gb=3.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID


class TestRecommendHigh:
    """HIGH: RAM >= 8GB and cores >= 4, but no GPU or low VRAM."""

    def test_high_eight_gb_four_cores_no_gpu(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=8,
            cpu_mhz=3000.0,
            ram_total_gb=8.0,
            ram_available_gb=4.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

    def test_high_sixteen_gb_four_cores_low_vram_gpu(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=8,
            cpu_mhz=3000.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=1.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH


class TestRecommendUltra:
    """ULTRA: GPU with >= 2GB VRAM + RAM >= 16GB + cores >= 8."""

    def test_ultra_gpu_with_vram(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=2.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ULTRA

    def test_ultra_gpu_with_large_vram(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=16,
            cpu_threads=32,
            cpu_mhz=4000.0,
            ram_total_gb=32.0,
            ram_available_gb=24.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=24.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ULTRA

    def test_high_not_ultra_few_cores(self):
        """GPU OK, RAM OK, but only 6 cores → HIGH not ULTRA."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=6,
            cpu_threads=12,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=4.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

    def test_high_not_ultra_less_ram(self):
        """GPU OK, cores OK, but RAM < 8GB → MID not HIGH."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=7.9,
            ram_available_gb=4.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=4.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID

    def test_mid_not_high_no_gpu_low_ram(self):
        """GPU with 1.9GB VRAM < 2 → HIGH falls back to MID if RAM < 8."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=8,
            cpu_mhz=3000.0,
            ram_total_gb=7.0,
            ram_available_gb=3.0,
            gpu_name="NVIDIA GeForce RTX",
            gpu_vram_gb=1.9,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID


# ── get_engine_recommendations() ────────────────────────────────────────────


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


# ── get_system_info_display() ───────────────────────────────────────────────


class TestGetSystemInfoDisplay:
    """Formatted system info display string."""

    def test_display_with_gpu(self):
        info = SystemInfo(
            cpu_name="Intel i7-13600KF",
            cpu_cores=14,
            cpu_threads=20,
            cpu_mhz=3500.0,
            ram_total_gb=32.0,
            ram_available_gb=16.0,
            gpu_name="NVIDIA GeForce RTX 4090",
            gpu_vram_gb=24.0,
            gpu_available=True,
            os_name="Windows",
            os_version="11",
            internet_available=True,
            internet_latency_ms=12.0,
        )
        display = HardwareScanner.get_system_info_display(info)
        assert "Intel i7-13600KF" in display
        assert "14" in display
        assert "20" in display
        assert "32.0GB" in display
        assert "NVIDIA GeForce RTX 4090" in display
        assert "24.0GB" in display
        assert "Windows" in display

    def test_display_without_gpu(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=2,
            cpu_threads=2,
            cpu_mhz=1000.0,
            ram_total_gb=4.0,
            ram_available_gb=2.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Linux",
            os_version="",
            internet_available=False,
            internet_latency_ms=None,
        )
        display = HardwareScanner.get_system_info_display(info)
        assert "GPU: Нет" in display
        assert "4.0GB" in display

    def test_display_has_newlines(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=4,
            cpu_mhz=1000.0,
            ram_total_gb=8.0,
            ram_available_gb=4.0,
            gpu_name="GPU",
            gpu_vram_gb=1.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        display = HardwareScanner.get_system_info_display(info)
        lines = display.split("\n")
        assert len(lines) >= 5  # At least CPU, cores, RAM, GPU, OS lines

    def test_display_no_crash_with_zero_latency(self):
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
            internet_available=True,
            internet_latency_ms=0.0,
        )
        display = HardwareScanner.get_system_info_display(info)
        assert isinstance(display, str)
        assert len(display) > 0


# ── scan() integration (mocked) ─────────────────────────────────────────────


class TestScanMethod:
    """Full scan() with mocked subprocess and platform calls."""

    @patch.object(HardwareScanner, "_cpu_name", return_value="Test CPU")
    @patch.object(HardwareScanner, "_cpu_cores", return_value=8)
    @patch.object(HardwareScanner, "_cpu_threads", return_value=16)
    @patch.object(HardwareScanner, "_cpu_mhz", return_value=3000.0)
    @patch.object(HardwareScanner, "_ram_total", return_value=16.0)
    @patch.object(HardwareScanner, "_ram_available", return_value=8.0)
    @patch.object(HardwareScanner, "_gpu_name", return_value="Test GPU")
    @patch.object(HardwareScanner, "_gpu_vram", return_value=8.0)
    @patch.object(HardwareScanner, "_gpu_available", return_value=True)
    def test_scan_returns_systeminfo(self, *_mocks):
        info = HardwareScanner.scan()
        assert isinstance(info, SystemInfo)
        assert info.cpu_name == "Test CPU"
        assert info.cpu_cores == 8
        assert info.gpu_available is True

    @patch.object(HardwareScanner, "_cpu_name", return_value="Real CPU")
    @patch.object(HardwareScanner, "_cpu_cores", return_value=4)
    @patch.object(HardwareScanner, "_cpu_threads", return_value=4)
    @patch.object(HardwareScanner, "_cpu_mhz", return_value=2000.0)
    @patch.object(HardwareScanner, "_ram_total", return_value=8.0)
    @patch.object(HardwareScanner, "_ram_available", return_value=4.0)
    @patch.object(HardwareScanner, "_gpu_name", return_value="No GPU")
    @patch.object(HardwareScanner, "_gpu_vram", return_value=0.0)
    @patch.object(HardwareScanner, "_gpu_available", return_value=False)
    @patch.object(HardwareScanner, "_check_internet", return_value=True)
    @patch.object(HardwareScanner, "_ping_latency", return_value=10.0)
    def test_scan_with_realistic_low_end(self, *_mocks):
        info = HardwareScanner.scan(network_probe=True)
        assert info.gpu_available is False
        assert info.ram_total_gb == 8.0
        assert info.internet_available is True
        assert info.internet_latency_ms == 10.0

    def test_scan_recommends_correctly(self):
        """scan() → recommend() pipeline works end-to-end."""
        with patch.object(HardwareScanner, "_cpu_name", return_value="X"):
            with patch.object(HardwareScanner, "_cpu_cores", return_value=8):
                with patch.object(HardwareScanner, "_cpu_threads", return_value=16):
                    with patch.object(HardwareScanner, "_cpu_mhz", return_value=3000.0):
                        with patch.object(HardwareScanner, "_ram_total", return_value=32.0):
                            with patch.object(HardwareScanner, "_ram_available", return_value=24.0):
                                with patch.object(HardwareScanner, "_gpu_name", return_value="GPU"):
                                    with patch.object(
                                        HardwareScanner, "_gpu_vram", return_value=24.0
                                    ):
                                        with patch.object(
                                            HardwareScanner, "_gpu_available", return_value=True
                                        ):
                                            with patch.object(
                                                HardwareScanner,
                                                "_check_internet",
                                                return_value=True,
                                            ):
                                                with patch.object(
                                                    HardwareScanner,
                                                    "_ping_latency",
                                                    return_value=5.0,
                                                ):
                                                    info = HardwareScanner.scan()
                                                    profile = HardwareScanner.recommend(info)
                                                    assert profile == HardwareProfile.ULTRA


# ── recommend edge cases ────────────────────────────────────────────────────


class TestRecommendEdgeCases:
    """Boundary conditions for recommend()."""

    def test_exactly_two_gb_vram_with_high_specs(self):
        """Exactly 2GB VRAM + 16GB RAM + 8 cores = ULTRA."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="GPU",
            gpu_vram_gb=2.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ULTRA

    def test_one_point_nine_vram_falls_to_high(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="GPU",
            gpu_vram_gb=1.9,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

    def test_exactly_eight_gb_ram(self):
        """Exactly 8GB + 4 cores = HIGH."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=8,
            cpu_mhz=3000.0,
            ram_total_gb=8.0,
            ram_available_gb=4.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

    def test_seven_point_nine_gb_falls_to_mid(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=4,
            cpu_threads=8,
            cpu_mhz=3000.0,
            ram_total_gb=7.9,
            ram_available_gb=4.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID

    def test_exactly_four_gb_ram(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=2,
            cpu_threads=2,
            cpu_mhz=1000.0,
            ram_total_gb=4.0,
            ram_available_gb=2.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID

    def test_three_point_nine_gb_falls_to_entry(self):
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=2,
            cpu_threads=2,
            cpu_mhz=1000.0,
            ram_total_gb=3.9,
            ram_available_gb=1.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.ENTRY

    def test_zero_ram_is_entry(self):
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
        assert HardwareScanner.recommend(info) == HardwareProfile.ENTRY

    def test_high_cores_no_gpu_falls_through(self):
        """16 cores, 32GB RAM, no GPU = HIGH (GPU is ULTRA gate)."""
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=16,
            cpu_threads=32,
            cpu_mhz=4000.0,
            ram_total_gb=32.0,
            ram_available_gb=24.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

    def test_ultra_requires_all_three(self):
        """Missing any one of GPU/16GB/8cores → drops one level."""
        # No GPU
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="No GPU",
            gpu_vram_gb=0.0,
            gpu_available=False,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH

        # 7GB RAM + GPU → MID (RAM < 8)
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=8,
            cpu_threads=16,
            cpu_mhz=3500.0,
            ram_total_gb=7.0,
            ram_available_gb=4.0,
            gpu_name="GPU",
            gpu_vram_gb=4.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.MID

        # 7 cores
        info = SystemInfo(
            cpu_name="CPU",
            cpu_cores=7,
            cpu_threads=14,
            cpu_mhz=3500.0,
            ram_total_gb=16.0,
            ram_available_gb=8.0,
            gpu_name="GPU",
            gpu_vram_gb=4.0,
            gpu_available=True,
            os_name="Windows",
            os_version="",
            internet_available=True,
            internet_latency_ms=None,
        )
        assert HardwareScanner.recommend(info) == HardwareProfile.HIGH
