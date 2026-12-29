from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from typing import TYPE_CHECKING

import pytest

from lindoma.core.community_voices import CommunityVoice
from lindoma.portable.upgrade_profile import plan_profile, verify_profile
from lindoma.tts.silero_assets import RU, _tree_hash

if TYPE_CHECKING:
    from pathlib import Path


def _write(root: Path, name: str, data: bytes) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_profile_allowlist(tmp_path: Path) -> None:
    included = {
        "config/settings.json": b'{"obs_password":"","accent_dictionary":{"word":"w+ord"}}',
        "config/calibration.json": b"{}",
        "config/voice_index.json": b"[]",
        "models/manifest.json": b"{}",
        "models/example.onnx": b"synthetic",
        "cache/piper/custom.onnx": b"synthetic",
        "cache/piper/custom.onnx.json": b"{}",
        "cache/piper/community_voices.json": b'{"voices":[]}',
        "cache/kokoro/model.onnx": b"synthetic",
        "cache/kokoro_ru/sveta-example.bin": b"synthetic",
    }
    excluded = (
        ".env",
        "logs/session.log",
        "config/session.json",
        "cache/piper/custom.onnx.part",
        "cache/previews/sample.wav",
        "cache/silero/runtime-dead/python.exe",
        "cache/silero/install.lock",
        "models/plugin.exe",
    )
    for name, data in included.items():
        _write(tmp_path, name, data)
    for name in excluded:
        _write(tmp_path, name, b"not copied")
    assert {path.as_posix() for path in plan_profile(tmp_path)} == set(included)
    verify_profile(tmp_path)


@pytest.mark.parametrize(
    "field", ["obs_password", "refresh_token", "client_secret", "userinfo", "query"]
)
def test_credential_metadata_rejected(tmp_path: Path, field: str) -> None:
    dummy = tmp_path.name
    if field == "userinfo":
        settings = {"remote": f"https://user:{dummy}@example.test"}
    elif field == "query":
        settings = {"remote": f"https://example.test/?api_key={dummy}"}
    else:
        settings = {"preferences": {field: dummy}}
    raw = json.dumps(settings).encode()
    path = _write(tmp_path, "config/settings.json", raw)
    with pytest.raises(ValueError, match="contains credentials"):
        plan_profile(tmp_path)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("raw", [b"{", b'{"duplicate":"one","duplicate":"two"}'])
def test_malformed_metadata_rejected(tmp_path: Path, raw: bytes) -> None:
    _write(tmp_path, "config/settings.json", raw)
    with pytest.raises(ValueError, match="malformed JSON"):
        plan_profile(tmp_path)


def test_bad_pinned_model_rejected(tmp_path: Path) -> None:
    name = RU.model.url.rpartition("/")[2]
    _write(tmp_path, f"cache/silero/{name}", b"damaged")
    with pytest.raises(ValueError, match="pinned size or SHA-256"):
        verify_profile(tmp_path)


def _runtime(root: Path) -> Path:
    generation = root / "cache/silero/runtime-good"
    _write(root, "cache/silero/active.txt", b"runtime-good")
    _write(generation, "python.exe", b"synthetic executable; must never run")
    _write(generation, "Lib/site-packages/worker.py", b"# test")
    (generation / "empty").mkdir()
    _write(generation, "Lib/__pycache__/worker.pyc", b"ignored")
    lock = {"schema_version": 1}
    _write(
        root,
        "src/lindoma/tts/assets/silero-runtime.json",
        json.dumps(lock).encode(),
    )
    _write(generation, "runtime-tree.sha256", _tree_hash(generation, lock, lambda: None).encode())
    return generation


def test_runtime_receipt_and_directory_plan(tmp_path: Path) -> None:
    generation = _runtime(tmp_path)
    plan = plan_profile(tmp_path)
    assert (generation / "empty").relative_to(tmp_path) in plan
    assert all("__pycache__" not in path.parts for path in plan)
    verify_profile(tmp_path)
    (generation / "python.exe").write_bytes(b"altered")
    with pytest.raises(ValueError, match="does not match the new release lock"):
        verify_profile(tmp_path)


def test_runtime_lock_changed(tmp_path: Path) -> None:
    _runtime(tmp_path)
    (tmp_path / "src/lindoma/tts/assets/silero-runtime.json").write_text(
        '{"schema_version":2}', encoding="utf8"
    )
    with pytest.raises(ValueError, match="does not match the new release lock"):
        verify_profile(tmp_path)


def test_runtime_pointer_traversal(tmp_path: Path) -> None:
    _write(tmp_path, "cache/silero/active.txt", b"runtime-../elsewhere")
    with pytest.raises(ValueError, match="Invalid active Silero runtime pointer"):
        plan_profile(tmp_path)


def test_runtime_unexpected_temp(tmp_path: Path) -> None:
    generation = _runtime(tmp_path)
    _write(generation, "download.part", b"temporary")
    with pytest.raises(ValueError, match="Unexpected private or temporary file"):
        plan_profile(tmp_path)


def test_custom_voice_receipt(tmp_path: Path) -> None:
    model, config = b"synthetic", b"{}"
    voice = CommunityVoice(
        repository="",
        commit="",
        path="example.onnx",
        language="en",
        model_size=len(model),
        model_sha256=hashlib.sha256(model).hexdigest(),
        config_size=len(config),
        config_sha256=hashlib.sha256(config).hexdigest(),
    )
    directory = tmp_path / "cache/piper"
    _write(directory, "community_voices.json", json.dumps({"voices": [asdict(voice)]}).encode())
    model_path = _write(directory, f"{voice.id}.onnx", model)
    _write(directory, f"{voice.id}.onnx.json", config)
    verify_profile(tmp_path)
    model_path.write_bytes(b"changed!!")
    with pytest.raises(ValueError, match="pinned size or SHA-256"):
        verify_profile(tmp_path)
