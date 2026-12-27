from unittest.mock import patch

from lindoma.hardware.scanner import HardwareScanner, _build_calibrate_engines


def test_hardware_scan_does_not_probe_external_services() -> None:
    with (
        patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")) as fetch,
        patch("lindoma.hardware.scanner.subprocess.run") as run,
        patch("lindoma.hardware.scanner.platform.system", return_value="Linux"),
    ):
        info = HardwareScanner.scan()
    fetch.assert_not_called()
    assert info.internet_available is None
    assert info.internet_latency_ms is None
    for call in run.call_args_list:
        assert call.args[0][0] != "ping"


def test_default_calibration_never_probes_or_builds_cloud_engine() -> None:
    with (
        patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")) as fetch,
        patch("lindoma.tts.piper_engine.PiperEngine") as piper,
        patch("lindoma.tts.edge_engine.EdgeTTSEngine") as edge,
    ):
        assert set(_build_calibrate_engines()) == {"piper"}
        fetch.assert_not_called()
        edge.assert_not_called()
        assert set(_build_calibrate_engines(internet=True)) == {"piper", "edge"}
        edge.assert_called_once()
        assert piper.call_count == 2
