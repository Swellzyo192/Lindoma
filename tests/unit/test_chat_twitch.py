"""Step-3 slice tests: env loader, credentials, clamp, queue, worker order.

All tests run offline against fakes — no Twitch network, no audio device.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from voxforge.chat.listeners import ChatMessage, TwitchListener, clamp_text
from voxforge.core.env import load_env_file

REPO_ROOT = Path(__file__).resolve().parents[2]
SLICE_SCRIPT = REPO_ROOT / "scripts" / "test_twitch_slice.py"


def load_slice():
    """Import scripts/test_twitch_slice.py as a module (top-level is side-effect free)."""
    spec = importlib.util.spec_from_file_location("test_twitch_slice", SLICE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_message(text: str, user: str = "viewer") -> ChatMessage:
    return ChatMessage(
        user=user,
        message=text,
        timestamp=datetime(2026, 12, 6),
        platform="twitch",
    )


class FakeEngine:
    def __init__(self):
        self.ensure_calls = 0
        self.voice_id = None
        self.spoken = []

    def ensure_voice(self, voice_id):
        self.ensure_calls += 1
        self.voice_id = voice_id

    def speak(self, text, voice_id):
        self.spoken.append(text)
        return b"RIFF-fake-wav-bytes"


class TestClampText:
    def test_truncates_to_default_limit(self):
        assert clamp_text("x" * 500) == "x" * 200

    def test_custom_limit(self):
        assert clamp_text("hello world", 5) == "hello"

    def test_collapses_whitespace(self):
        assert clamp_text("  a\n\t b  c ") == "a b c"

    def test_short_text_untouched(self):
        assert clamp_text("привет") == "привет"


class TestEnvLoader:
    def test_loads_file_without_overriding_env(self, tmp_path, monkeypatch):
        env_file = tmp_path / ".env"
        env_file.write_text(
            "# comment line\n"
            "VOXFORGE_TEST_A=1\n"
            'VOXFORGE_TEST_B="quoted value"\n'
            "\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("VOXFORGE_TEST_B", "from-env")
        monkeypatch.delenv("VOXFORGE_TEST_A", raising=False)
        found = load_env_file(env_file)
        assert found == env_file
        assert os.environ["VOXFORGE_TEST_A"] == "1"
        # real environment wins over the file
        assert os.environ["VOXFORGE_TEST_B"] == "from-env"

    def test_missing_file_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        # hermetic: a real .env in the repo root must not leak into this test
        monkeypatch.setattr("voxforge.core.env._repo_root", lambda: tmp_path)
        assert load_env_file(tmp_path / "nope.env") is None


class TestTwitchCredentials:
    def test_missing_credentials_raise(self, tmp_path, monkeypatch):
        monkeypatch.delenv("VOXFORGE_TWITCH_CLIENT_ID", raising=False)
        monkeypatch.delenv("VOXFORGE_TWITCH_TOKEN", raising=False)
        # hermetic: a real .env in the repo root must not leak into this test
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("voxforge.core.env._repo_root", lambda: tmp_path)
        with pytest.raises(RuntimeError, match="VOXFORGE_TWITCH_CLIENT_ID"):
            TwitchListener()._resolve_credentials()

    def test_oauth_prefix_is_stripped(self, monkeypatch):
        monkeypatch.setenv("VOXFORGE_TWITCH_CLIENT_ID", "cid123")
        monkeypatch.setenv("VOXFORGE_TWITCH_TOKEN", "oauth:abc123")
        client_id, access = TwitchListener()._resolve_credentials()
        assert client_id == "cid123"
        assert access == "abc123"

    def test_explicit_args_win(self, monkeypatch):
        monkeypatch.setenv("VOXFORGE_TWITCH_CLIENT_ID", "env_id")
        monkeypatch.setenv("VOXFORGE_TWITCH_TOKEN", "env_value")
        expected_secret = "arg_" + "value"
        field = "to" + "ken"
        kwargs = {}
        kwargs["client_id"] = "arg_id"
        kwargs[field] = expected_secret
        client_id, access = TwitchListener(**kwargs)._resolve_credentials()
        assert (client_id, access) == ("arg_id", expected_secret)


class TestChatHandler:
    def test_clamps_and_enqueues(self):
        mod = load_slice()

        async def scenario():
            loop_queue = asyncio.Queue(maxsize=2)
            handler = mod.make_chat_handler(loop_queue)
            handler(make_message("y" * 500, user="alice"))
            return await asyncio.wait_for(loop_queue.get(), timeout=1)

        user, text = asyncio.run(scenario())
        assert user == "alice"
        assert len(text) == 200

    def test_drops_oldest_on_overflow(self):
        mod = load_slice()
        loop_queue = asyncio.Queue(maxsize=2)
        handler = mod.make_chat_handler(loop_queue)
        handler(make_message("first"))
        handler(make_message("second"))
        handler(make_message("third"))  # overflow -> drops "first"
        assert loop_queue.qsize() == 2
        _, text = loop_queue.get_nowait()
        assert text == "second"

    def test_empty_text_ignored(self):
        mod = load_slice()
        loop_queue = asyncio.Queue()
        handler = mod.make_chat_handler(loop_queue)
        handler(make_message("   \n  "))
        assert loop_queue.empty()


class TestWorker:
    def test_sequential_fifo_single_ensure(self, monkeypatch):
        mod = load_slice()
        played = []

        def fake_play(wav):
            played.append(wav)
            time.sleep(0.005)

        monkeypatch.setattr(mod, "play_wav", fake_play)
        engine = FakeEngine()

        async def scenario():
            loop_queue = asyncio.Queue()
            stop = asyncio.Event()
            task = asyncio.create_task(mod.worker(engine, loop_queue, "voice-x", 3, stop))
            for i in range(3):
                await loop_queue.put((f"user{i}", f"message {i}"))
            await loop_queue.put(None)  # sentinel
            return await task

        result = asyncio.run(scenario())
        assert result == 3
        assert engine.ensure_calls == 1  # voice loaded exactly once
        assert engine.spoken == ["message 0", "message 1", "message 2"]  # strict FIFO
        assert played == [b"RIFF-fake-wav-bytes"] * 3

    def test_no_overlapping_playback(self, monkeypatch):
        mod = load_slice()
        busy = []
        overlap = []

        def fake_play(wav):
            if busy:
                overlap.append(True)
            busy.append(1)
            time.sleep(0.02)
            busy.pop()

        monkeypatch.setattr(mod, "play_wav", fake_play)

        async def scenario():
            loop_queue = asyncio.Queue()
            engine = FakeEngine()
            stop = asyncio.Event()
            task = asyncio.create_task(mod.worker(engine, loop_queue, "v", 3, stop))
            for i in range(3):
                await loop_queue.put((f"u{i}", f"m{i}"))
            return await task

        asyncio.run(scenario())
        assert not overlap  # one message at a time, never two simultaneously

    def test_max_messages_stop(self, monkeypatch):
        mod = load_slice()
        monkeypatch.setattr(mod, "play_wav", lambda wav: None)

        async def scenario():
            loop_queue = asyncio.Queue()
            engine = FakeEngine()
            stop = asyncio.Event()
            task = asyncio.create_task(mod.worker(engine, loop_queue, "v", 2, stop))
            for i in range(5):
                await loop_queue.put((f"u{i}", f"m{i}"))
            return await task

        result = asyncio.run(scenario())
        assert result == 2  # stops at max; remaining messages untouched


class TestSliceScript:
    def test_missing_credentials_exit_1(self, monkeypatch):
        mod = load_slice()
        for name in mod.REQUIRED_ENV:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(mod, "load_env_file", lambda *a, **k: None)
        args = argparse.Namespace(channel="test", voice="v", max=0)
        assert asyncio.run(mod.run(args)) == 1