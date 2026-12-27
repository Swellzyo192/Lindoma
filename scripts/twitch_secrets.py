"""Twitch tokens for detect-secrets: its own detectors miss strings this short."""

from __future__ import annotations

import re

from detect_secrets.plugins.base import RegexBasedDetector
from typing_extensions import override

TOKENS = (
    re.compile(r"oauth:([a-z0-9]{30})\b"),
    re.compile(r"(?i:token|secret)[\"']?\s*[:=]\s*[\"']?([a-z0-9]{30})\b"),
)


class TwitchTokenDetector(RegexBasedDetector):
    @property
    @override
    def secret_type(self) -> str:
        return "Twitch Token"

    @property
    @override
    def denylist(self) -> tuple[re.Pattern[str], ...]:
        return TOKENS
