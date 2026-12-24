"""Tests for lindoma.obs module."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from lindoma.obs import (
    BROWSER_SOURCE_HTML,
    OBS_DEFAULT_PORT,
)

# ─── Browser Source HTML ───────────────────────────────────────


class TestBrowserSourceHTML:
    def test_html_is_valid_html(self):
        assert BROWSER_SOURCE_HTML.strip().startswith("<!DOCTYPE html>")
        assert "</html>" in BROWSER_SOURCE_HTML

    def test_html_contains_title(self):
        assert "<title>Lindoma Queue</title>" in BROWSER_SOURCE_HTML

    def test_html_contains_queue_styles(self):
        assert ".current" in BROWSER_SOURCE_HTML
        assert ".queue" in BROWSER_SOURCE_HTML
        assert ".queue-item" in BROWSER_SOURCE_HTML

    def test_html_uses_its_own_origin_and_queue_metadata(self):
        assert "fetch('/api/queue')" in BROWSER_SOURCE_HTML
        assert "fetch('/api/queue/current')" in BROWSER_SOURCE_HTML
        assert "fetch('/api/voices')" in BROWSER_SOURCE_HTML
        assert "http://" not in BROWSER_SOURCE_HTML
        assert "hiddenText(item.text_length)" in BROWSER_SOURCE_HTML

    def test_html_contains_auto_refresh(self):
        assert "REFRESH_MS = 3000" in BROWSER_SOURCE_HTML
        assert "setInterval" in BROWSER_SOURCE_HTML

    def test_html_contains_status_dot(self):
        assert "status-dot" in BROWSER_SOURCE_HTML
        assert "#4caf50" in BROWSER_SOURCE_HTML  # green
        assert "#f44336" in BROWSER_SOURCE_HTML  # red

    def test_html_contains_voice_count_display(self):
        assert "voice-count" in BROWSER_SOURCE_HTML


# ─── Constants ─────────────────────────────────────────────────


class TestConstants:
    def test_obs_default_port(self):
        assert OBS_DEFAULT_PORT == 4455
