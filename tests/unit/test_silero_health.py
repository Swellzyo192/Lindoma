"""Warm-up, failure codes and recovery of the Silero process."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

import pytest
from silero_process import FakeSilero
from stream_session import SILERO_VOICE, Session, Speakers, wait_for

from lindoma.core.diagnostics import export_diagnostics
from lindoma.core.logger import LOG_FILENAME, configure_logging, reset_logging
from lindoma.core.speech import Speaker
from lindoma.tts import silero_assets, silero_worker
from lindoma.tts.silero_engine import SileroEngine, SileroNotReadyError, SileroWorkerError
from lindoma.tts.silero_errors import FAILURES
from lindoma.ui import i18n
from lindoma.ui.error_text import error_text
from lindoma.user_paths import UserDataPaths
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def silero(tmp_path: Path) -> Iterator[FakeSilero]:
    engine = FakeSilero(tmp_path)
    yield engine
    engine.close()


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch, silero: FakeSilero) -> Session:
    # The clips of the fake process are real WAV data, not the text.
    monkeypatch.setattr(Speakers, "_read", _read_clip)
    result = Session(monkeypatch, voice=SILERO_VOICE)
    result.controller._engines["silero"] = silero
    return result


def _read_clip(speakers: Speakers, _source: object, dtype: str) -> tuple[object, int]:
    import numpy as np

    speakers.started.append("clip")
    return np.ones(100, dtype=dtype), 1000


def _failures(session: Session) -> list[str]:
    return [text for text, kind in session.statuses if kind == "error"]


def test_model_is_loaded_before_the_first_message(session: Session, silero: FakeSilero) -> None:
    silero.load_s = 0.3
    with session:
        assert wait_for(lambda: silero.has_warm_worker)
        assert wait_for(lambda: any("Голос готов" in text for text, _ in session.statuses))
        session.push("привет")
        assert wait_for(lambda: session.controller.played == 1)
    assert silero.starts == 1


def test_stop_ends_the_loading(session: Session, silero: FakeSilero) -> None:
    silero.first_reply = "hang"
    with session:
        assert wait_for(lambda: silero.starts)
        started = time.monotonic()
        session.controller.stop()
        assert time.monotonic() - started < 2
        assert not session.controller.running
    assert not _failures(session)


@pytest.mark.parametrize(
    ("first_reply", "code"),
    [
        (str(silero_worker.DAMAGED), "damaged"),
        (str(silero_worker.NO_MEMORY), "no_memory"),
        ("exit", "process_failed"),
        ("hang", "timeout"),
    ],
)
def test_self_check_names_the_reason(silero: FakeSilero, first_reply: str, code: str) -> None:
    silero.first_reply = first_reply
    silero._loading_limit = 1.0
    with pytest.raises(SileroWorkerError) as error:
        silero.warm_up(SILERO_VOICE)
    assert error.value.code == code
    assert not silero.has_warm_worker


def test_unstartable_process_is_not_a_missing_package(
    silero: FakeSilero, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(silero, "_command", lambda: [str(tmp_path / "absent")])
    with pytest.raises(SileroWorkerError) as error:
        silero.warm_up(SILERO_VOICE)
    assert error.value.code == "process_failed"
    assert str(tmp_path) not in str(error.value)


def test_missing_and_incomplete_package(tmp_path: Path) -> None:
    engine = SileroEngine(tmp_path)
    with pytest.raises(SileroNotReadyError) as error:
        engine.ensure_voice(SILERO_VOICE)
    assert error.value.code == "not_installed"
    silero_assets.file_path(tmp_path, silero_assets.RU.model).write_bytes(
        b"model without a runtime"
    )
    with pytest.raises(SileroNotReadyError) as error:
        engine.ensure_voice(SILERO_VOICE)
    assert error.value.code == "damaged"


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (MemoryError(), silero_worker.NO_MEMORY),
        (RuntimeError("DefaultCPUAllocator: can't allocate memory"), silero_worker.NO_MEMORY),
        (OSError("[WinError 1455] Файл подкачки слишком мал"), silero_worker.NO_MEMORY),
        (ValueError("model integrity"), silero_worker.DAMAGED),
    ],
)
def test_worker_recognizes_a_lack_of_memory(error: Exception, status: int) -> None:
    assert silero_worker._status(error, silero_worker.DAMAGED) == status


def test_unreadable_phrase_keeps_the_process(silero: FakeSilero) -> None:
    with pytest.raises(SileroWorkerError) as error:
        silero.speak("ошибка", SILERO_VOICE)
    assert error.value.code == "phrase"
    assert silero.speak("привет", SILERO_VOICE).startswith(b"RIFF")
    assert silero.starts == 1


@pytest.mark.parametrize("text", ["сбой", "зависание"])
def test_next_message_uses_a_fresh_process(session: Session, silero: FakeSilero, text: str) -> None:
    controller = session.controller
    controller._synthesis_timeout_s = 1.0
    with session:
        assert wait_for(lambda: silero.has_warm_worker)
        session.push(text, "привет", "пока")
        assert wait_for(lambda: controller.played == 2)
        assert controller._dropped == 1
    assert len(_failures(session)) == 1
    assert silero.starts == 2


def test_broken_process_is_not_restarted_forever(session: Session, silero: FakeSilero) -> None:
    with session:
        assert wait_for(lambda: silero.has_warm_worker)
        silero.first_reply = "exit"
        session.push("сбой", *["привет"] * 10)
        assert wait_for(lambda: not session.controller.running)
    assert silero.starts == 3
    assert session.controller._dropped == 3


def test_failed_start_ends_the_session_with_a_code(
    session: Session, silero: FakeSilero, tmp_path: Path
) -> None:
    paths = UserDataPaths(root=tmp_path, portable=True)
    reset_logging()
    configure_logging(paths)
    silero.first_reply = str(silero_worker.DAMAGED)
    session.controller.describe_error = error_text
    with session:
        assert wait_for(lambda: not session.controller.running)
    assert _failures(session) == [f"Ошибка: {FAILURES['damaged'][0]}"]
    exported = tmp_path / "exported.jsonl"
    export_diagnostics(paths.log_dir / LOG_FILENAME, exported)
    reset_logging()
    events = [json.loads(line) for line in exported.read_text("utf-8").splitlines()]
    failed = [event for event in events if event["event"] == "synthesis_failed"]
    assert failed[-1]["error_type"] == "damaged"
    assert failed[-1]["engine"] == "silero"


def test_loading_limit_stops_the_process(silero: FakeSilero) -> None:
    silero.first_reply = "hang"
    speaker = Speaker(ENGINES["silero"], silero, SILERO_VOICE, loading_timeout_s=0.3)
    with pytest.raises(TimeoutError):
        speaker.load()
    silero.first_reply = "0"
    patient = Speaker(ENGINES["silero"], silero, SILERO_VOICE)
    assert patient.synthesize("привет", speed=1.0).wav.startswith(b"RIFF")


def test_reasons_follow_the_language(monkeypatch: pytest.MonkeyPatch) -> None:
    assert error_text(SileroWorkerError("no_memory")) == FAILURES["no_memory"][0]
    monkeypatch.setattr(i18n, "system_language", lambda: "en")
    assert error_text(SileroWorkerError("no_memory")) == FAILURES["no_memory"][1]
    assert error_text(TimeoutError("synthesis")) == FAILURES["timeout"][1]
    assert error_text(ValueError("own text")) == "own text"
