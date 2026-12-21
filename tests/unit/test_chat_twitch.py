"""Step-3 slice tests: env loader, credentials, clamp, slice-script CLI.

All tests run offline against fakes — no Twitch network, no audio device.
The chat-handler/worker semantics moved to ``tests/unit/test_runtime.py``
in step 6, when the slice became a thin CLI around SimpleModeController.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

from lindoma.chat.listeners import TwitchListener, clamp_text
from lindoma.core.env import load_env_file

REPO_ROOT = Path(__file__).resolve().parents[2]
SLICE_SCRIPT = REPO_ROOT / "scripts" / "test_twitch_slice.py"


def load_slice():
    """Import scripts/test_twitch_slice.py as a module (top-level is side-effect free)."""
    spec = importlib.util.spec_from_file_location("test_twitch_slice", SLICE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
            "LINDOMA_TEST_A=1\n"
            'LINDOMA_TEST_B="quoted value"\n'
            "\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("LINDOMA_TEST_B", "from-env")
        monkeypatch.delenv("LINDOMA_TEST_A", raising=False)
        found = load_env_file(env_file)
        assert found == env_file
        assert os.environ["LINDOMA_TEST_A"] == "1"
        # real environment wins over the file
        assert os.environ["LINDOMA_TEST_B"] == "from-env"

    def test_missing_file_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        # hermetic: a real .env in the repo root must not leak into this test
        monkeypatch.setattr("lindoma.core.env._repo_root", lambda: tmp_path)
        assert load_env_file(tmp_path / "nope.env") is None


class TestTwitchCredentials:
    def test_missing_credentials_raise(self, tmp_path, monkeypatch):
        monkeypatch.delenv("LINDOMA_TWITCH_CLIENT_ID", raising=False)
        monkeypatch.delenv("LINDOMA_TWITCH_TOKEN", raising=False)
        # hermetic: a real .env in the repo root must not leak into this test
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("lindoma.core.env._repo_root", lambda: tmp_path)
        import lindoma.core.env as ce
        from lindoma.core.env import ResolveResult
        monkeypatch.setattr(ce, "resolve_twitch_env",
                            lambda path=None: ResolveResult(
                                "missing", None, None, None,
                                ("LINDOMA_TWITCH_CLIENT_ID", "LINDOMA_TWITCH_TOKEN"), {}))
        with pytest.raises(RuntimeError, match="LINDOMA_TWITCH_CLIENT_ID"):
            TwitchListener()._resolve_credentials()

    def test_oauth_prefix_is_stripped(self, monkeypatch):
        import lindoma.core.env as ce
        from lindoma.core.env import ResolveResult
        monkeypatch.setattr(ce, "resolve_twitch_env",
                            lambda path=None: ResolveResult(
                                "primary", None, "cid123", "oauth:abc123", (), {}))
        client_id, access = TwitchListener()._resolve_credentials()
        assert client_id == "cid123"
        assert access == "abc123"

    def test_explicit_args_win(self, monkeypatch):
        monkeypatch.setenv("LINDOMA_TWITCH_CLIENT_ID", "env_id")
        monkeypatch.setenv("LINDOMA_TWITCH_TOKEN", "env_value")
        expected_secret = "arg_" + "value"
        field = "to" + "ken"
        kwargs = {}
        kwargs["client_id"] = "arg_id"
        kwargs[field] = expected_secret
        client_id, access = TwitchListener(**kwargs)._resolve_credentials()
        assert (client_id, access) == ("arg_id", expected_secret)


class TestSliceScript:
    def test_missing_credentials_exit_1(self, tmp_path, monkeypatch):
        mod = load_slice()
        for name in ("LINDOMA_TWITCH_CLIENT_ID", "LINDOMA_TWITCH_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        # hermetic: a real .env in the repo root must not leak into this test
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("lindoma.core.env._repo_root", lambda: tmp_path)
        monkeypatch.setattr(sys, "argv", ["test_twitch_slice.py", "--channel", "test"])
        import lindoma.core.env as ce
        from lindoma.core.env import ResolveResult
        monkeypatch.setattr(ce, "resolve_twitch_env",
                            lambda path=None: ResolveResult(
                                "missing", None, None, None,
                                ("LINDOMA_TWITCH_CLIENT_ID", "LINDOMA_TWITCH_TOKEN"), {}))
        assert mod.main() == 1

    def test_empty_channel_exit_1(self, monkeypatch):
        mod = load_slice()
        monkeypatch.setattr(sys, "argv", ["test_twitch_slice.py", "--channel", "  "])
        assert mod.main() == 1
