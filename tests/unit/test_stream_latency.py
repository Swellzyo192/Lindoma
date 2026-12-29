from __future__ import annotations

import json
import sys
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING

import numpy as np
import pytest
from stream_session import Session, wait_for

from lindoma.core.bounded import StageStoppedError
from lindoma.core.diagnostics import export_diagnostics
from lindoma.core.language import use_language
from lindoma.core.latency import SAMPLE_LIMIT, StageTiming, StreamLatency
from lindoma.core.logger import configure_logging, reset_logging
from lindoma.core.message_filters import FilterSettings
from lindoma.core.playback import Output, write_samples
from lindoma.ui.diagnostics_section import DiagnosticsSection
from lindoma.user_paths import current

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def test_bounded_nearest_rank() -> None:
    stats = StreamLatency()
    assert not stats.snapshot().stages
    for i in range(SAMPLE_LIMIT + 12):
        stats.observe("intake", float(i))
    for invalid in (float("nan"), float("inf"), -1, 1e20):
        stats.observe("intake", invalid)
    stats.cancel_turn()
    stats.remove_waiting()
    snapshot = stats.snapshot()
    assert snapshot.stages == {"intake": StageTiming(256, 139, 255)}
    assert (snapshot.cancelled_turns, snapshot.removed_waiting) == (1, 1)
    snapshot.stages.clear()
    assert "intake" in stats.snapshot().stages


@pytest.mark.parametrize("fail", [False, True])
def test_first_write_after_success(monkeypatch: pytest.MonkeyPatch, *, fail: bool) -> None:
    calls: list[str] = []

    class Stream:
        def __enter__(self) -> None:
            return

        def __exit__(self, *_args: object) -> None:
            return

        def write(self, _block: object) -> None:
            calls.append("write")
            if fail:
                message = "synthetic write failure"
                raise OSError(message)

    def open_stream(**_options: object) -> Stream:
        return Stream()

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=open_stream))
    output = Output(
        started=lambda: calls.append("open"), first_write=lambda: calls.append("first"), strict=True
    )
    signal = np.ones(80, dtype=np.float32)
    if fail:
        with pytest.raises(OSError, match="synthetic write failure"):
            write_samples(signal, 1000, output)
        assert calls == ["open", "write"]
    else:
        write_samples(signal, 1000, output)
        assert calls[:4] == ["open", "write", "first", "write"]
        assert calls.count("first") == 1


def test_cancel_before_audio_never_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    cancel = threading.Event()
    calls: list[str] = []
    cancel.set()

    def open_stream(**_options: object) -> None:
        calls.append("open")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(OutputStream=open_stream))
    with pytest.raises(StageStoppedError):
        write_samples(
            np.ones(80, dtype=np.float32),
            1000,
            Output(cancel=cancel, first_write=lambda: calls.append("first")),
        )
    assert calls == []


@pytest.fixture
def log_path() -> Iterator[Path]:
    reset_logging()
    path = configure_logging(current())
    yield path
    reset_logging()


def test_real_controller_paths_and_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log_path: Path
) -> None:
    canary = "sensitive_fixture_text"
    settings = FilterSettings(cooldown_seconds=0.0, swear_words=["blocked"])
    with Session(monkeypatch, settings=settings) as session:
        session.push("blocked", canary)
        assert wait_for(lambda: session.controller.played == 1)
    snapshot = session.controller.latency_snapshot()
    assert snapshot.stages["intake"].samples == 2
    assert all(
        snapshot.stages[key].samples == 1
        for key in (
            "turn_wait",
            "voice_load",
            "synthesis",
            "first_write",
            "intake_to_write",
            "playback",
        )
    )
    assert snapshot.stages["intake_to_write"].p50_ms >= snapshot.stages["first_write"].p50_ms
    assert snapshot.cancelled_turns == 0
    export = tmp_path / "export.jsonl"
    assert export_diagnostics(log_path, export) > 0
    data = export.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in data.splitlines()]
    assert canary not in data
    assert "channel_one" not in data
    assert "viewer" not in data
    assert "message_id" not in data
    assert "session_id" not in data
    summary = [row for row in rows if row["event"] == "stream_latency_summary"]
    assert {row["stage"] for row in summary} == set(snapshot.stages)
    assert {row["samples"] for row in summary} == {1, 2}


def test_skip_before_playback_and_remove_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    session.engine.hold()
    with session:
        session.push("first", "second")
        assert wait_for(lambda: session.controller.inflight_message and session.engine.spoken)
        assert wait_for(lambda: session.controller.pending_count == 2)
        first, second = session.controller.pending_messages
        assert session.controller.skip_waiting(second.message_id)
        assert not session.controller.skip_waiting(second.message_id)
        assert session.controller.skip(first.message_id)
        session.engine.free.set()
        assert wait_for(lambda: session.controller.latency_snapshot().cancelled_turns == 1)
    snapshot = session.controller.latency_snapshot()
    assert snapshot.cancelled_turns == 1
    assert snapshot.removed_waiting == 1
    assert "playback" not in snapshot.stages
    assert "first_write" not in snapshot.stages
    assert session.controller.played == 0


@pytest.mark.parametrize(
    ("locale", "title", "stage"),
    [
        ("ru", "Озвучено: 1", "Приём до первого блока"),
        ("en", "Spoken: 1", "Intake to first write"),
    ],
)
def test_gui_summary_localized(
    monkeypatch: pytest.MonkeyPatch, locale: str, title: str, stage: str
) -> None:
    use_language(locale)
    with Session(monkeypatch) as session:
        session.push("synthetic")
        assert wait_for(lambda: session.controller.played == 1)
        section = DiagnosticsSection(session.controller)
        section.refresh_summary()
        text = section.summary.text()
        assert title in text
        assert stage in text
        assert "synthetic" not in text
        section.resize(350, 480)
        section.show()
        assert section.summary.wordWrap()
        section.close()


def test_stopped_after_write_is_not_completed(monkeypatch: pytest.MonkeyPatch) -> None:
    session = Session(monkeypatch)
    session.speakers.hold()
    with session:
        session.push("first", "waiting")
        assert wait_for(lambda: "first_write" in session.controller.latency_snapshot().stages)
        session.controller.clear()
        assert wait_for(lambda: session.controller.pending_count == 1)
        session.controller.stop()
    snapshot = session.controller.latency_snapshot()
    assert snapshot.cancelled_turns == 1
    assert snapshot.stages["first_write"].samples == 1
    assert "playback" not in snapshot.stages
    assert session.controller.played == 0
