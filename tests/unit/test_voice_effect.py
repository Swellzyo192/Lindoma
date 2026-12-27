"""The voice effect: the exchange with the RVC server and its place in a session."""

from __future__ import annotations

import contextlib
import json
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from rvc_server import MODEL_ID, RvcServer, make_wav
from stream_session import Session, wait_for

from lindoma.core import voice_effect
from lindoma.core.bounded import StageStoppedError
from lindoma.core.diagnostics import export_diagnostics
from lindoma.core.settings_store import update_settings
from lindoma.core.voice_effect import (
    EFFECT_FAILURES,
    EffectError,
    EffectSettings,
    SessionEffect,
    VoiceModel,
    apply_effect,
    list_models,
    load_effect_settings,
    save_effect_settings,
)
from lindoma.user_paths import current

if TYPE_CHECKING:
    import threading
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def server() -> Iterator[RvcServer]:
    with RvcServer() as running:
        save_effect_settings(EffectSettings(enabled=True, port=running.port, model_id=MODEL_ID))
        yield running


def never() -> bool:
    return False


def failure_code(wav: bytes | None = None) -> str:
    with pytest.raises(EffectError) as failure:
        apply_effect(wav or make_wav(), never)
    return failure.value.code


# -- settings ----------------------------------------------------------------


def test_effect_is_off_by_default() -> None:
    assert load_effect_settings() == EffectSettings(enabled=False, port=8000)
    assert apply_effect(b"anything", never) == b"anything"


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": 1},
        {"port": 0},
        {"port": 65536},
        {"port": True},
        {"port": "8000"},
        {"model_id": None},
        {"model_id": ""},
        {"model_name": 5},
    ],
)
def test_malformed_settings_turn_the_effect_off(change: dict[str, Any]) -> None:
    saved = EffectSettings(enabled=True, port=8000, model_id=MODEL_ID, model_name="Голос")
    save_effect_settings(saved)
    assert load_effect_settings() == saved

    def damage(data: dict[str, Any]) -> None:
        data["voice_effect"].update(change)

    update_settings(current().settings_file, damage)
    assert not load_effect_settings().enabled


# -- exchange ----------------------------------------------------------------


def test_server_gets_only_the_sound_and_the_model(
    server: RvcServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    source = make_wav()
    assert apply_effect(source, never) == server.reply
    ((path, body),) = server.requests
    assert urlsplit(path).path == "/api/v1/convert"
    assert parse_qs(urlsplit(path).query) == {
        "model_id": [MODEL_ID],
        "output_format": ["wav"],
        "f0_method": ["rmvpe"],
        "index_rate": ["0"],
    }
    assert source in body
    assert b'name="audio"' in body
    assert not {"Cookie", "Authorization"} & server.headers.keys()


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "effect_no_model"), (500, "effect_server"), (302, "effect_server")],
)
def test_refusal_of_the_server_has_a_reason(server: RvcServer, status: int, code: str) -> None:
    server.status = status
    assert failure_code() == code
    assert len(server.requests) == 1


def test_unusable_replies_are_refused(server: RvcServer) -> None:
    good = make_wav()
    replies = [
        b"",
        b"<html>",
        good[:-1],
        good[:30],
        make_wav(channels=2),
        make_wav(rate=4000),
        make_wav(0),
        make_wav(0.3),
        make_wav(3),
    ]
    for reply in replies:
        server.reply = reply
        assert failure_code() == "effect_reply"


def test_damaged_header_raises_no_other_error(server: RvcServer) -> None:
    good = make_wav(0.05)
    for position in range(44):
        for value in (0, 127, 255):
            server.reply = good[:position] + bytes([value]) + good[position + 1 :]
            with contextlib.suppress(EffectError):
                apply_effect(good, never)


def test_huge_reply_is_cut_off(server: RvcServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice_effect, "_MAX_AUDIO", 10_000)
    assert failure_code() == "effect_reply"
    assert server.requests


def test_missing_server_is_named(server: RvcServer) -> None:
    server.close()
    assert failure_code() == "effect_unavailable"


def test_late_reply_is_not_awaited(server: RvcServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice_effect, "CONVERT_TIMEOUT_S", 0.1)
    server.hold()
    started = time.monotonic()
    assert failure_code() == "effect_timeout"
    assert time.monotonic() - started < 1


def test_cancel_ends_the_wait(server: RvcServer) -> None:
    server.hold()
    with pytest.raises(StageStoppedError):
        apply_effect(make_wav(), lambda: bool(server.requests))


def test_models_are_listed_by_the_name_of_their_file(server: RvcServer) -> None:
    assert list_models(server.port) == [VoiceModel(MODEL_ID, "Мой голос")]
    replies: list[object] = [[], {}, {"models": 5}, {"models": [{}]}, {"models": ["x"]}]
    for reply in replies:
        server.models = reply
        with pytest.raises(EffectError, match="Simple RVC API"):
            list_models(server.port)


# -- session -----------------------------------------------------------------


def test_reason_is_reported_when_it_changes(
    server: RvcServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    reasons: list[str] = []
    effect = SessionEffect(lambda failure: reasons.append(failure.code if failure else ""))
    source = make_wav()
    server.status = 404
    assert [effect.apply(source, never) for _ in range(3)] == [source] * 3
    assert reasons == ["effect_no_model"]
    server.status = 200
    assert effect.apply(source, never) == effect.apply(source, never) == server.reply
    assert reasons == ["effect_no_model", ""]
    monkeypatch.setattr(voice_effect, "CONVERT_TIMEOUT_S", 0.1)
    server.hold()
    asked = len(server.requests)
    assert [effect.apply(source, never) for _ in range(3)] == [source] * 3
    assert reasons[2:] == ["effect_timeout"]
    assert len(server.requests) == asked + 1


class EffectSession(Session):
    """Speaks real clips and keeps what was played."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(monkeypatch)
        self.played: list[bytes] = []
        speak, play = self.engine.speak, self.controller._play_current

        def speak_clip(text: str, voice_id: str, **_options: object) -> bytes:
            speak(text, voice_id)
            return make_wav()

        def play_clip(wav: bytes, cancel: threading.Event, received_at: float) -> None:
            self.played.append(wav)
            play(b"clip", cancel, received_at)

        monkeypatch.setattr(self.engine, "speak", speak_clip)
        monkeypatch.setattr(self.controller, "_play_current", play_clip)


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> EffectSession:
    return EffectSession(monkeypatch)


def _warnings(session: EffectSession) -> list[str]:
    return [text for text, kind in session.statuses if kind == "warning"]


def test_stream_plays_the_converted_speech(server: RvcServer, session: EffectSession) -> None:
    with session:
        session.speakers.hold()
        session.push("раз", "два")
        # The second one is converted while the first one plays.
        assert wait_for(lambda: len(server.requests) == 2)
        assert len(session.played) == 1
        session.speakers.free.set()
        assert wait_for(lambda: session.controller.played == 2)
    assert session.played == [server.reply] * 2
    assert not _warnings(session)


def test_failed_effect_never_drops_a_message(server: RvcServer, session: EffectSession) -> None:
    server.status = 500
    with session:
        session.push("раз", "два", "три")
        assert wait_for(lambda: session.controller.played == 3)
        assert _warnings(session) == [EFFECT_FAILURES["effect_server"][0]]
        server.status = 200
        session.push("четыре")
        assert wait_for(lambda: session.controller.played == 4)
    assert session.played == [make_wav()] * 3 + [server.reply]
    assert _warnings(session)[1:] == [""]


def test_skip_ends_a_running_conversion(server: RvcServer, session: EffectSession) -> None:
    with session:
        server.hold()
        session.push("раз")
        assert wait_for(lambda: len(server.requests) == 1)
        message = session.controller.inflight_message
        assert message is not None
        assert session.controller.skip(message.message_id)
        assert wait_for(lambda: session.controller.inflight_message is None, timeout=1)
        server.free.set()
        session.push("два")
        assert wait_for(lambda: session.controller.played == 1)
    assert len(session.played) == 1
    assert not _warnings(session)


def test_removed_message_is_not_converted_to_the_end(
    server: RvcServer, session: EffectSession
) -> None:
    with session:
        session.speakers.hold()
        session.push("раз")
        assert wait_for(lambda: session.speakers.started)
        server.hold()
        session.push("два")
        assert wait_for(lambda: len(server.requests) == 2)
        waiting = session.controller.pending_messages[-1]
        assert session.controller.skip_waiting(waiting.message_id)
        session.speakers.free.set()
        assert wait_for(lambda: session.controller._speech._task is None or _done(session))
    assert len(session.played) == 1


def _done(session: EffectSession) -> bool:
    task = session.controller._speech._task
    return task is not None and task.done()


def test_stop_ends_a_running_conversion(server: RvcServer, session: EffectSession) -> None:
    with session:
        server.hold()
        session.push("раз")
        assert wait_for(lambda: server.requests)
        started = time.monotonic()
        session.controller.stop()
        assert time.monotonic() - started < 1
        assert not session.controller.running
    assert not session.played


def test_log_has_codes_and_the_report_keeps_them(
    server: RvcServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log = Mock()
    monkeypatch.setattr(voice_effect, "_log", log)
    apply_effect(make_wav(), never)
    server.status = 500
    failure_code()
    done, failed = log.log.call_args_list
    assert done.args == ("voice_effect_completed",)
    assert done.kwargs.keys() == {"duration_ms"}
    assert failed.args == ("voice_effect_failed",)
    assert failed.kwargs == {"level": "error", "error_type": "effect_server"}
    source, export = tmp_path / "runtime.log", tmp_path / "share.jsonl"
    event = {"event": "voice_effect_failed", **failed.kwargs}
    source.write_text(json.dumps(event | {"model_id": MODEL_ID}), encoding="utf-8")
    export_diagnostics(source, export)
    assert json.loads(export.read_text(encoding="utf-8")) == event
