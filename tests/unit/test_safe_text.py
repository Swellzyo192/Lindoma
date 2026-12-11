"""G1 regression - chat-carrying UI surfaces render external text literally.

Every QLabel that can carry chat text (user names, messages), voice names or
status lines is pinned to ``Qt.TextFormat.PlainText`` via
:func:`lindoma.ui.safe_text.plain`, so HTML-looking input (``<img src=x>``,
``<a href=...>``, entities, bare ``<`` / ``>``) renders as literal text instead
of being interpreted as markup. Tooltips have no ``setTextFormat``, so tooltip
text goes through :func:`lindoma.ui.safe_text.tooltip` (``html.escape``).

Surfaces covered:
  * queue_panel  - QueueCard message/user/platform labels, QueuePanel status
  * toast        - ToastWidget title + message labels
  * voice_picker - VoiceCard name + language/engine/quality badges
  * voice_catalog- VoiceCatalogCard name + status labels
  * simple_mode  - status + recommendation labels
  * main_window  - status bar label
"""

from __future__ import annotations

import html as _html
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

QtWidgets = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from lindoma.ui.safe_text import plain, tooltip


# HTML-looking payloads that must render literally, never as markup.
PAYLOADS = [
    '<img src=x onerror=alert(1)>',
    '<a href="http://evil">link</a>',
    '&lt;entity&gt;&amp;',
    'bare < and > and <<>>',
    '<b>bold</b><i>italic</i>',
]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _labels_with_text(widget, text):
    """All child QLabels whose current text equals ``text``."""
    return [lbl for lbl in widget.findChildren(QLabel) if lbl.text() == text]


def _assert_plain(label):
    assert label.textFormat() == Qt.TextFormat.PlainText, (
        f"label text is not pinned to PlainText (got {label.textFormat()})"
    )


# ─── the helpers themselves ───────────────────────────────────────

class TestSafeTextHelpers:
    def test_plain_pins_plaintext_format(self, qapp):
        label = QLabel("<b>hi</b>")
        assert label.textFormat() == Qt.TextFormat.AutoText  # Qt default
        plain(label)
        assert label.textFormat() == Qt.TextFormat.PlainText

    def test_plain_returns_same_label(self, qapp):
        label = QLabel()
        assert plain(label) is label

    def test_plain_keeps_text_literal(self, qapp):
        label = plain(QLabel("<img src=x>"))
        assert label.text() == "<img src=x>"
        _assert_plain(label)

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_tooltip_escapes_markup(self, payload):
        escaped = tooltip(payload)
        assert "<" not in escaped
        assert ">" not in escaped
        # escaping is lossless: unescaping restores the original payload
        assert _html.unescape(escaped) == payload

    def test_tooltip_leaves_plain_text_unchanged(self):
        assert tooltip("Простой текст 123") == "Простой текст 123"

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_tooltip_of_payload_has_no_bare_angle_brackets(self, payload):
        # the escaped form contains only &lt; / &gt; entities, never raw < >
        escaped = tooltip(payload)
        assert escaped.count("<") == 0
        assert escaped.count(">") == 0


# ─── queue_panel ──────────────────────────────────────────────────

class _FakeMsg:
    def __init__(self, message, user="viewer", platform="twitch"):
        self.message = message
        self.user = user
        self.platform = platform
        self.is_subscriber = False
        self.is_vip = False
        self.is_mod = False


class TestQueueCardPlainText:
    def _card(self, message, user="viewer", platform="twitch"):
        from lindoma.ui.queue_panel import QueueCard
        return QueueCard(_FakeMsg(message, user=user, platform=platform))

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_message_label_is_plain(self, qapp, payload):
        card = self._card(payload)
        found = _labels_with_text(card, payload)
        assert found, "message label not found in QueueCard"
        for lbl in found:
            _assert_plain(lbl)

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_user_badge_is_plain(self, qapp, payload):
        card = self._card("plain message", user=payload)
        found = _labels_with_text(card, payload)
        assert found, "user badge not found in QueueCard"
        for lbl in found:
            _assert_plain(lbl)

    def test_platform_badge_is_plain(self, qapp):
        card = self._card("msg", platform="<b>plat</b>")
        found = _labels_with_text(card, "<b>plat</b>".upper())
        assert found, "platform badge not found in QueueCard"
        for lbl in found:
            _assert_plain(lbl)


class TestQueuePanelPlainText:
    def test_status_label_is_plain(self, qapp):
        from lindoma.ui.queue_panel import QueuePanel
        registry = MagicMock()
        with patch("lindoma.ui.queue_panel.QTimer"):
            panel = QueuePanel(registry)
        _assert_plain(panel.status_label)
        panel.status_label.setText("<img src=x>")
        assert panel.status_label.text() == "<img src=x>"
        _assert_plain(panel.status_label)


# ─── toast ────────────────────────────────────────────────────────

def _toast(message, title="title"):
    from lindoma.ui.toast import ToastWidget
    # A real QWidget parent: ToastWidget calls super().__init__(parent), which
    # rejects a MagicMock. Keep a Python reference to the parent on the toast so
    # GC does not delete the C++ parent (and with it the child toast) while we
    # still inspect the labels.
    parent = QWidget()
    toast = ToastWidget(title, message, duration=1000, parent=parent)
    toast._keepalive_parent = parent
    return toast


class TestToastPlainText:
    def _toast(self, message, title="title"):
        from lindoma.ui.toast import ToastWidget
        return ToastWidget(title, message, duration=1000, parent=_toast_parent())

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_message_label_is_plain(self, qapp, payload):
        toast = _toast(payload)
        found = _labels_with_text(toast, payload)
        assert found, "message label not found in ToastWidget"
        for lbl in found:
            _assert_plain(lbl)

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_title_label_is_plain(self, qapp, payload):
        toast = _toast("body", title=payload)
        # INFO toast prefixes the title with "INFO: "
        found = _labels_with_text(toast, "INFO: " + payload)
        assert found, "title label not found in ToastWidget"
        for lbl in found:
            _assert_plain(lbl)


# ─── voice_picker ─────────────────────────────────────────────────

def _fake_voice(name):
    return SimpleNamespace(
        name=name,
        language_name="<b>lang</b>",
        source=SimpleNamespace(value="edge"),
        quality=SimpleNamespace(value="neural"),
        is_cloud=False,
    )


class TestVoiceCardPlainText:
    def _card(self, name):
        from lindoma.ui.voice_picker import VoiceCard
        return VoiceCard(_fake_voice(name))

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_name_label_is_plain(self, qapp, payload):
        card = self._card(payload)
        name_label = card.findChild(QLabel, "voice-name")
        assert name_label is not None, "voice-name label not found"
        assert name_label.text() == payload
        _assert_plain(name_label)

    def test_metadata_badges_are_plain(self, qapp):
        card = self._card("voice")
        for obj_name in ("lang-badge", "engine-badge", "quality-badge"):
            lbl = card.findChild(QLabel, obj_name)
            assert lbl is not None, f"{obj_name} not found"
            _assert_plain(lbl)


# ─── voice_catalog ────────────────────────────────────────────────

class TestVoiceCatalogCardPlainText:
    def _card(self, name):
        from lindoma.ui.voice_catalog import CatalogVoice, VoiceCatalogCard
        voice = CatalogVoice(
            id="v1", name=name, engine="edge", language="ru", gender="female",
            quality="high", size_mb=0.0, download_url=None, is_local=False,
        )
        return VoiceCatalogCard(voice)

    @pytest.mark.parametrize("payload", PAYLOADS)
    def test_name_label_is_plain(self, qapp, payload):
        card = self._card(payload)
        assert card._name_label.text() == payload
        _assert_plain(card._name_label)

    def test_status_label_is_plain(self, qapp):
        card = self._card("voice")
        _assert_plain(card._status_label)
        card._status_label.setText("<img src=x>")
        assert card._status_label.text() == "<img src=x>"
        _assert_plain(card._status_label)


# ─── simple_mode ──────────────────────────────────────────────────

FAKE_OUTPUT_DEVICES = None  # built in-fixture from audio_devices.OutputDevice


class TestSimpleModePlainText:
    @pytest.fixture
    def window(self, qapp, monkeypatch):
        from lindoma.core import audio_devices
        from lindoma.ui.simple_mode import SimpleModeWindow
        fake_devices = [
            audio_devices.OutputDevice(index=0, name="Speakers", is_default=True),
            audio_devices.OutputDevice(index=1, name="CABLE Input"),
        ]
        monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
        monkeypatch.setattr(
            audio_devices, "list_output_devices", lambda *a, **k: list(fake_devices)
        )
        monkeypatch.setattr(audio_devices, "save_output_device", lambda name, path=None: None)
        controller = MagicMock()
        controller.running = False
        win = SimpleModeWindow(controller=controller)
        yield win
        win.close()

    def _label(self, window, obj_name):
        lbl = window.centralWidget().findChild(QLabel, obj_name)
        assert lbl is not None, f"{obj_name} label not found"
        return lbl

    def test_status_label_is_plain(self, window):
        lbl = self._label(window, "status")
        _assert_plain(lbl)
        lbl.setText("<img src=x>")
        assert lbl.text() == "<img src=x>"
        _assert_plain(lbl)

    def test_recommendation_label_is_plain(self, window):
        lbl = self._label(window, "recommendation")
        _assert_plain(lbl)


# ─── main_window ──────────────────────────────────────────────────

class TestMainWindowPlainText:
    @pytest.fixture
    def window(self, qapp):
        from PyQt6.QtWidgets import QWidget
        from lindoma.ui import main_window as mw_mod
        from lindoma.ui.main_window import MainWindow
        registry = MagicMock()
        registry.list_voices.return_value = []
        with patch("lindoma.ui.main_window.VoicePicker") as MockVP, \
             patch("lindoma.ui.main_window.QueuePanel") as MockQP, \
             patch("lindoma.ui.main_window._fade_in"), \
             patch("lindoma.ui.main_window._slide_up"):
            vp = QWidget()
            qp = QWidget()
            MockVP.return_value = vp
            MockQP.return_value = qp
            win = MainWindow(registry)
        yield win
        win.close()

    def test_status_label_is_plain(self, window):
        _assert_plain(window.status_label)
        window.status_label.setText("<img src=x>")
        assert window.status_label.text() == "<img src=x>"
        _assert_plain(window.status_label)