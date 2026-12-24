"""Plain-text safety helpers for UI surfaces that render external text.

Chat text (user names, messages), voice names/descriptions and status lines
are external, potentially HTML-looking input. Qt labels interpret HTML by
default (``Qt.TextFormat.AutoText``), so ``<img src=x>`` or ``<b>bold</b>``
in a chat message would be rendered as markup instead of literal text.

Every chat-carrying label is therefore pinned to ``Qt.TextFormat.PlainText``
via :func:`plain`. Tooltips have no ``setTextFormat``, so tooltip text is
escaped with :func:`tooltip` (``html.escape``) instead — that renders the
markup literally in the tooltip popup.
"""

from __future__ import annotations

import html

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel


def plain(label: QLabel) -> QLabel:
    """Pin a label to plain text (no HTML interpretation) and return it.

    Use at construction time so every later ``setText`` renders literally::

        self._status_label = plain(QLabel("Ready"))
    """
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def tooltip(text: str) -> str:
    """Escape text for safe use as a Qt tooltip.

    Tooltips render a rich-text subset but expose no ``setTextFormat``, so
    escaping is the only way to make ``<img src=x>`` / ``<a href=...>`` /
    bare ``<`` / ``>`` / entities show up literally.
    """
    return html.escape(text, quote=False)
