"""Compare URL host spellings against Qt's offline URL implementation."""

from __future__ import annotations

import sys
import unicodedata

import pytest

from lindoma.core.message_filters import FilterSettings, MessageFilter

pytest.importorskip("PyQt6.QtCore")

from PyQt6.QtCore import QUrl


def test_all_unicode_spellings_of_address_parts() -> None:
    skip = MessageFilter(FilterSettings(link_mode="skip"))
    replace = MessageFilter(FilterSettings(link_mode="replace"))
    # One native mapping per scalar. The two sentinels distinguish ignored characters
    # from separators and letters. No live browser, resolver or network is involved.
    probes = {
        b"x.com": "example{}com",
        b"xcom": "example.c{}om",
        b"xccom": "example.{}om",
        b"xocom": "example.c{}m",
        b"xmcom": "example.co{}",
    }
    for value in range(sys.maxunicode + 1):
        char = chr(value)
        if unicodedata.category(char) == "Cs":
            continue
        candidate = probes.get(bytes(QUrl.toAce(f"x{char}com")))
        # Chat also hides dot/at lookalikes that an IDNA host would reject.
        separator = unicodedata.normalize("NFKC", char)
        if separator == ".":
            candidate = "example{}com"
        elif separator == "@":
            candidate = "viewer{}example.test"
        if candidate is not None and not char.isspace():
            word = candidate.format(char)
            assert skip.check_content(word).reason_code == "link", hex(value)
            assert replace.check_content(word).text == "ссылка", hex(value)
