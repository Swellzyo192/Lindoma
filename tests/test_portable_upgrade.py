"""Regression tests for safe portable upgrades and model integrity reuse."""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import asdict
from typing import TYPE_CHECKING

import pack_portable
import pytest

from lindoma.core import message_filters, stress, voice_downloader
from lindoma.core.community_voices import CommunityVoice
from lindoma.tts import silero_assets
from lindoma.tts.kokoro_engine import KokoroEngine
from lindoma.tts.silero_engine import SileroEngine
from lindoma.user_paths import UserDataPaths, apply_user_paths, current

if TYPE_CHECKING:
    from pathlib import Path


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _seed_user_profile(bundle: Path) -> tuple[str, dict[str, str]]:
    (bundle / "config").mkdir(parents=True, exist_ok=True)
    (bundle / "cache" / "piper").mkdir(parents=True, exist_ok=True)
    (bundle / "cache" / "kokoro").mkdir(parents=True, exist_ok=True)
    (bundle / "cache" / "silero").mkdir(parents=True, exist_ok=True)

    settings_file = bundle / "config" / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "session": {"platform": "twitch", "channel": "demo_channel"},
                "filters": {"cooldown_seconds": 7.0, "link_mode": "replace"},
                "accent_dictionary": {"замок": "з+амок"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    onnx_bytes = b"synthetic-custom-piper-model-bytes"
    cfg_bytes = json.dumps({"audio": {"sample_rate": 22050}}).encode("utf-8")
    voice = CommunityVoice(
        repository="",
        commit="",
        path="demo.onnx",
        language="ru",
        model_size=len(onnx_bytes),
        model_sha256=hashlib.sha256(onnx_bytes).hexdigest(),
        config_size=len(cfg_bytes),
        config_sha256=hashlib.sha256(cfg_bytes).hexdigest(),
    )
    own_id = voice.id
    onnx_file = bundle / "cache" / "piper" / f"{own_id}.onnx"
    cfg_file = bundle / "cache" / "piper" / f"{own_id}.onnx.json"
    meta_file = bundle / "cache" / "piper" / "community_voices.json"
    onnx_file.write_bytes(onnx_bytes)
    cfg_file.write_bytes(cfg_bytes)
    meta_file.write_text(json.dumps({"voices": [asdict(voice)]}), encoding="utf-8")

    tracked = [settings_file, onnx_file, cfg_file, meta_file]
    return own_id, {str(p.relative_to(bundle)): _sha256(p) for p in tracked}


def _pack_release(tmp_path: Path, version: str) -> Path:
    src = tmp_path / f"stage-{version}"
    src.mkdir(parents=True)
    (src / "lindoma.bat").write_text(f"echo {version}\n", encoding="utf-8")
    (src / "config").mkdir()
    (src / "config" / "settings.json").write_text("{}", encoding="utf-8")
    (src / ".env").write_text("LINDOMA_TWITCH_TOKEN=synthetic", encoding="utf-8")
    archive_path = tmp_path / f"Lindoma-Portable-v{version}.zip"
    pack_portable.pack(src, archive_path, prefix="Lindoma-Portable")
    return archive_path


def test_portable_upgrade_preserves_user_data_and_reuses_valid_voice(tmp_path: Path) -> None:
    install_root = tmp_path / "install"
    bundle = install_root / "Lindoma-Portable"
    bundle.mkdir(parents=True)
    (bundle / "lindoma.bat").write_text("echo 0.5.3\n", encoding="utf-8")
    own_id, before_hashes = _seed_user_profile(bundle)

    new_zip = _pack_release(tmp_path, "0.5.4")
    with zipfile.ZipFile(new_zip) as archive:
        archive.extractall(install_root)

    for rel, expected in before_hashes.items():
        assert _sha256(bundle / rel) == expected
    assert "0.5.4" in (bundle / "lindoma.bat").read_text(encoding="utf-8")

    previous = current()
    apply_user_paths(UserDataPaths(root=bundle, portable=True))
    try:
        assert message_filters.load_filter_settings().cooldown_seconds == 7.0
        assert stress.load_dictionary() == {"замок": "з+амок"}
        assert voice_downloader.is_voice_installed(own_id)
        assert voice_downloader.is_voice_intact(own_id)
    finally:
        apply_user_paths(previous)


def test_damaged_or_incompatible_models_are_not_treated_as_ready(tmp_path: Path) -> None:
    bundle = tmp_path / "Lindoma-Portable"
    piper_dir = bundle / "cache" / "piper"
    kokoro_dir = bundle / "cache" / "kokoro"
    silero_dir = bundle / "cache" / "silero"
    for directory in (piper_dir, kokoro_dir, silero_dir):
        directory.mkdir(parents=True)

    (piper_dir / "ru_RU-irina-medium.onnx").write_bytes(b"corrupted")
    (piper_dir / "ru_RU-irina-medium.onnx.json").write_bytes(b'{"audio":{"sample_rate":22050}}')
    (kokoro_dir / "kokoro-v1.0.onnx").write_bytes(b"corrupted")
    (silero_dir / "v5_6_ru.pt").write_bytes(b"corrupted")

    assert not voice_downloader.is_voice_installed("ru_RU-irina-medium", piper_dir)
    assert not voice_downloader.is_voice_intact("ru_RU-irina-medium", piper_dir)
    assert not KokoroEngine(kokoro_dir).is_ready()
    assert not silero_assets.files_present(silero_dir, silero_assets.RU)
    assert not SileroEngine(silero_dir).is_ready()


def test_silero_runtime_receipt_reuses_compatible_and_rejects_mismatch(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime-1"
    runtime.mkdir()
    (runtime / "python.exe").write_bytes(b"fake-python")
    lock = {"version": "1"}
    digest = silero_assets._tree_hash(runtime, lock, lambda: None)
    (runtime / silero_assets._RECEIPT).write_text(digest + "\n", encoding="utf-8")

    assert silero_assets._intact(runtime, lock, lambda: None)
    assert not silero_assets._intact(runtime, {"version": "2"}, lambda: None)

    (runtime / "python.exe").write_bytes(b"tampered")
    assert not silero_assets._intact(runtime, lock, lambda: None)


def test_corrupted_upgrade_archive_leaves_user_profile_untouched(tmp_path: Path) -> None:
    install_root = tmp_path / "install"
    bundle = install_root / "Lindoma-Portable"
    bundle.mkdir(parents=True)
    _, before_hashes = _seed_user_profile(bundle)

    broken_zip = tmp_path / "broken.zip"
    broken_zip.write_bytes(b"PK\x03\x04truncated-archive")

    with pytest.raises(zipfile.BadZipFile), zipfile.ZipFile(broken_zip) as archive:
        archive.extractall(install_root)

    for rel, expected in before_hashes.items():
        assert _sha256(bundle / rel) == expected
