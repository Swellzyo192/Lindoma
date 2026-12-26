"""Desktop language selection, no network or synthesis."""
import unittest
from unittest.mock import Mock, patch
try:
    from PyQt6.QtWidgets import QApplication, QCheckBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "Qt required")
class LanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.pairs = [("de-DE-KatjaNeural","de"), ("ru-RU-Test","ru"),
                     ("en-US-AvaMultilingualNeural","en"), ("en-US-Test","en"),
                     ("ar-SA-Test","ar")]

    def test_popup_order_multi_reset_and_refresh(self):
        from lindoma.ui.language_filter import LanguageFilter
        f = LanguageFilter()
        self.addCleanup(f.close)
        f.set_options(["ru-RU","de","EN","ar","en_US"], True)
        self.assertEqual(f.keys, ["en","ru","universal","ar","de"])
        f.show()
        f.showPopup()
        self.app.processEvents()
        boxes = f._menu.findChildren(QCheckBox)
        boxes[0].click()
        boxes[1].click()
        self.assertTrue(f._menu.isVisible())
        self.assertEqual(f.currentText(), "ENG, RU")
        f._menu.close()
        f.set_options(["en","ru","ja"])
        self.assertEqual(f.selected, {"en","ru"})
        f.showPopup()
        self.app.processEvents()
        f._menu.findChildren(QPushButton)[0].click()
        self.assertFalse(f.selected)
        f._menu.close()

    def test_catalog(self):
        from lindoma.ui.voice_catalog import CatalogVoice,VoiceCatalogWindow
        w=VoiceCatalogWindow(entries=[CatalogVoice(k,k,"edge",lang,"female","high") for k,lang in self.pairs])
        self.addCleanup(w.close)
        f=w._language_combo
        f._set(["en","ru"])
        self.assertEqual(w.card_count(),3)
        f._set(["universal"])
        self.assertEqual(w.card_count(),1)
        f._set(["en","universal"])
        self.assertEqual(w.card_count(),2)
        w._reset_filters()
        self.assertEqual(w.card_count(),5)

    def test_library(self):
        from lindoma.ui.voice_picker import VoicePicker
        from lindoma.voices.model import Voice,VoiceSource,VoiceQuality
        voices=[Voice(k,k,VoiceSource.EDGE,lang,lang,VoiceQuality.HIGH) for k,lang in self.pairs]
        reg=Mock(languages=[],available_sources=[])
        reg.filter_voices.return_value=[]
        reg.is_favorite.return_value=False
        picker=VoicePicker(reg)
        self.addCleanup(picker.close)
        picker._finish_scan(voices)
        picker.lang_combo._set(["ru","en"])
        self.assertEqual(picker._list_widget.count(),3)
        picker._finish_scan(voices[::-1])
        self.assertEqual(picker.lang_combo.selected,{"ru","en"})
        picker.lang_combo._set(["universal"])
        self.assertEqual(picker._list_widget.count(),1)

    def test_stream(self):
        from lindoma.ui.simple_mode import SimpleModeWindow
        from lindoma.core.runtime import VoiceOption,SimpleModeController
        options=[VoiceOption(k,k,"edge",language=lang) for k,lang in self.pairs]
        with patch.object(SimpleModeController,"list_voices",return_value=options):
            w=SimpleModeWindow()
            self.addCleanup(w.close)
            w.lang_filter._set(["en","ru"])
            def visible():
                return sum(not w._voice_list.item(i).isHidden() for i in range(w._voice_list.count()))
            self.assertEqual(visible(),3)
            w.lang_filter._set(["universal"])
            self.assertEqual(visible(),1)
            w._reset()
            self.assertEqual(visible(),5)

    def test_stream_field_toggles_popup_without_losing_multiselect(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from lindoma.ui.simple_mode import SimpleModeWindow
        from lindoma.core.runtime import VoiceOption, SimpleModeController

        options = [VoiceOption(k, k, "edge", language=lang) for k, lang in self.pairs]
        with patch.object(SimpleModeController, "list_voices", return_value=options):
            window = SimpleModeWindow()
            self.addCleanup(window.close)
            window.show()
            self.app.processEvents()
            field = window.lang_filter
            left = Qt.MouseButton.LeftButton
            for point in (field.rect().center(), QPoint(field.width() - 6, field.height() // 2)):
                with self.subTest(point=point):
                    QTest.mouseClick(field, left, pos=point)
                    self.app.processEvents()
                    menu = field._menu
                    self.assertTrue(menu.isVisible())
                    boxes = menu.findChildren(QCheckBox)
                    for box in boxes[:2]:
                        if not box.isChecked():
                            QTest.mouseClick(box, left, pos=QPoint(6, box.height() // 2))
                    self.assertEqual(field.selected, {"en", "ru"})
                    self.assertIs(field._menu, menu)
                    self.assertEqual(sum(not window._voice_list.item(i).isHidden()
                                         for i in range(window._voice_list.count())), 3)
                    QTest.mouseClick(field, left, pos=point)
                    self.app.processEvents()
                    self.assertIsNone(field._menu)
                    self.assertEqual(field.selected, {"en", "ru"})

    def test_popup_grab_dismissal_escape_and_done(self):
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget
        from lindoma.ui.language_filter import LanguageFilter

        window = QWidget()
        self.addCleanup(window.close)
        window.resize(320, 220)
        field = LanguageFilter()
        field.setParent(window)
        field.setGeometry(20, 20, 165, 30)
        field.set_options(["ru", "en", "de"])
        window.show()
        self.app.processEvents()
        left = Qt.MouseButton.LeftButton
        for anchor in (True, False):
            with self.subTest(replayed_target_is_anchor=anchor):
                QTest.mouseClick(field, left)
                self.app.processEvents()
                menu = field._menu
                self.assertTrue(menu.isVisible())
                no_replay = []
                menu.aboutToHide.connect(lambda m=menu: no_replay.append(
                    m.testAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)))
                # Address the native window, not the widget: the Qt popup
                # grab routes the pointer press/release to the open menu.
                point = field.mapTo(window, field.rect().center()) if anchor else QPoint(5, 5)
                QTest.mouseClick(window.windowHandle(), left, pos=point)
                self.app.processEvents()
                self.assertIsNone(field._menu)
                self.assertEqual(no_replay, [anchor])
        for method in ("escape", "done"):
            with self.subTest(method=method):
                field.setFocus()
                QTest.keyClick(field, Qt.Key.Key_F4)
                self.app.processEvents()
                self.assertTrue(field._menu.isVisible())
                if method == "escape":
                    QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Escape)
                else:
                    done = field._menu.findChildren(QPushButton)[-1]
                    QTest.mouseClick(done, left)
                self.app.processEvents()
                self.assertIsNone(field._menu)

    def test_long_popup_keeps_anchor_visible_near_screen_edge(self):
        from PyQt6.QtCore import QPoint, QRect
        from PyQt6.QtWidgets import QWidget
        from lindoma.ui.language_filter import LanguageFilter

        w = QWidget()
        self.addCleanup(w.close)
        screen = w.screen().availableGeometry()
        w.setGeometry(screen.adjusted(20, 20, -20, -20))
        field = LanguageFilter()
        field.setParent(w)
        field.resize(180, 32)
        field.set_options([f"x{i}" for i in range(25)])
        w.show()
        self.app.processEvents()
        for y in (w.height() // 2, w.height() - 45):
            field.move(20, y)
            field.showPopup()
            self.app.processEvents()
            rect = field._menu.frameGeometry()
            self.assertFalse(rect.intersects(QRect(field.mapToGlobal(QPoint()), field.size())))
            self.assertTrue(screen.contains(rect))
            field._menu.close()

    def test_search_never_shows_as_a_standalone_window(self):
        from PyQt6.QtCore import QEvent, QObject
        from PyQt6.QtWidgets import QLineEdit, QMenu, QWidget
        from lindoma.ui.language_filter import LanguageFilter

        class WindowProbe(QObject):
            def __init__(self):
                super().__init__()
                self.unexpected = []

            def eventFilter(self, obj, event):
                if (event.type() == QEvent.Type.Show and isinstance(obj, QWidget)
                        and obj.isWindow() and not isinstance(obj, QMenu)):
                    self.unexpected.append(type(obj).__name__)
                return False

        f = LanguageFilter()
        self.addCleanup(f.close)
        f.show()
        self.app.processEvents()
        probe = WindowProbe()
        self.app.installEventFilter(probe)
        try:
            for n in (10, 11, 76):
                f.set_options(["x"+str(i) for i in range(n)])
                f.showPopup()
                self.app.processEvents()
                search = f._menu.findChild(QLineEdit)
                self.assertEqual(search.isVisible(), n > 10)
                self.assertFalse(search.isWindow())
                self.assertTrue(f._menu.isVisible())
                f._menu.close()
                self.app.processEvents()
        finally:
            self.app.removeEventFilter(probe)
        self.assertEqual(probe.unexpected, [])
