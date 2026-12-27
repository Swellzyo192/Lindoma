"""Language of the texts for people, without Qt; the desktop interface chooses it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class _State:
    language: str = "ru"


_STATE = _State()


def language() -> str:
    return _STATE.language


def use_language(name: str) -> None:
    _STATE.language = name


def tr(ru: str, en: str) -> str:
    """Pick the text of the current language. Do not call it at import time."""
    return ru if language() == "ru" else en
