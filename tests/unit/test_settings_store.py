"""Regression coverage for independent writers of one settings document."""

import concurrent.futures
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from lindoma.core import audio_devices, message_filters, settings_store, voice_settings
from lindoma.portable import LindomaSettings


def test_concurrent_settings_writes_preserve_fields(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"existing": 7}', encoding="utf-8")
    gate = threading.Barrier(3)

    def invoke(fn, *args):
        gate.wait(timeout=5)
        return fn(*args, path=path)

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        futures = [
            pool.submit(invoke, audio_devices.save_output_device, "device"),
            pool.submit(invoke, voice_settings.save_voice_tuning, "voice", 0.6, 1.1),
            pool.submit(
                invoke, message_filters.save_filter_settings, message_filters.FilterSettings()
            ),
        ]
        for future in futures:
            future.result(timeout=5)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["existing"] == 7
    assert payload["output_device"] == "device"
    assert payload["voice_settings"]["voice"]["volume"] == 0.6
    assert "filters" in payload


def test_failed_replace_preserves_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text('{"portable": true}', encoding="utf-8")

    def fail(*args):
        raise PermissionError("test: busy file")

    monkeypatch.setattr(settings_store.os, "replace", fail)
    with pytest.raises(PermissionError):
        audio_devices.save_output_device("other", path)
    assert settings_store.read_settings(path) == {"portable": True}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json", "settings.json.lock"]


def test_portable_preferences_save_preserves_other_sections(tmp_path):
    path = tmp_path / "settings.json"
    voice_settings.save_voice_tuning("voice", 0.6, 1.1, path)
    LindomaSettings(output_device="new").save(path)
    assert voice_settings.get_voice_tuning("voice", path).volume == 0.6
    assert audio_devices.load_output_device(path) == "new"


def test_engines_import_before_core_in_fresh_process():
    src = Path(__file__).resolve().parents[2] / "src"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import lindoma.tts; from lindoma.core import APIServer; assert APIServer",
        ],
        env={**os.environ, "PYTHONPATH": str(src)},
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


def test_console_defaults_to_desktop_but_accepts_explicit_headless(monkeypatch):
    from unittest.mock import Mock

    from lindoma import cli

    gui = Mock(return_value=0)
    server = Mock(return_value=0)
    monkeypatch.setattr(cli, "launch_gui", gui)
    monkeypatch.setattr(cli, "launch_server", server)
    monkeypatch.setattr(sys, "argv", ["lindoma"])
    assert cli.desktop_main() == 0
    assert cli.main(["--headless", "--port", "8123"], default_gui=True) == 0
    gui.assert_called_once()
    assert server.call_args.args[1:3] == ("127.0.0.1", 8123)
