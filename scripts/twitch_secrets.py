"""Detect Twitch-shaped credentials in OAuth strings and credential assignments."""

from __future__ import annotations

import re

from detect_secrets.plugins.base import RegexBasedDetector


class TwitchTokenDetector(RegexBasedDetector):
    @property
    def secret_type(self) -> str:
        return "Twitch Token"

    denylist = (
        re.compile(r"\boauth:([a-z0-9]{30})(?![A-Za-z0-9_-])", re.ASCII),
        re.compile(
            r"""(?i:\b(?:twitch[_-])?(?:(?:access|refresh)[_-]token|client[_-]secret|token|secret))"""
            r"""["']?\s*[:=]\s*["']?([a-z0-9]{30})(?![A-Za-z0-9_-])""",
            re.ASCII,
        ),
    )
