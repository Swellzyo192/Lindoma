"""Appearance, one shared live theme and atomic profile settings."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6 import QtWidgets as W

from lindoma.ui.appearance import AppearanceSection
from lindoma.ui.theme import (
    ACCENTS,
    MODES,
    Appearance,
    current_palette,
    normalize,
    palette_for,
    theme_manager,
)
from lindoma.user_paths import UserDataPaths


@pytest.fixture
def app():
    obj = W.QApplication.instance() or W.QApplication([])
    yield obj
    theme_manager().load(None)


@pytest.mark.parametrize("portable", [True, False])
def test_atomic_profile_roundtrip_and_reset(app, tmp_path, portable):
    with patch.object(Path, "home", return_value=tmp_path / "profile"):
        path = UserDataPaths(tmp_path, portable=portable).settings_file
    assert path.is_relative_to(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"voice":{"speed":1.1},"appearance":{"other":true}}')
    mgr = theme_manager()
    mgr.load(path)
    existing = W.QDialog()
    existing.show()
    dialog = AppearanceSection()
    dialog.show()
    dialog.mode.setCurrentIndex(dialog.mode.findData("light"))
    dialog.accent.setCurrentIndex(dialog.accent.findData("violet"))
    app.processEvents()
    assert mgr.active == Appearance("light", "violet")
    assert existing.palette().window().color().name() == current_palette().BG_PRIMARY
    future = W.QDialog()
    assert future.palette().highlight().color().name() == current_palette().ACCENT
    data = json.loads(path.read_text())
    assert data == {
        "voice": {"speed": 1.1},
        "appearance": {"other": True, "mode": "light", "accent": "violet"},
    }
    mgr.load(None)
    mgr.load(path)
    assert mgr.active == Appearance("light", "violet")
    dialog.reset.click()
    assert mgr.active == Appearance() and not dialog.reset.isEnabled()
    assert json.loads(path.read_text())["voice"] == {"speed": 1.1}
    existing.close()
    dialog.close()


def test_save_failure_keeps_previous_theme(app, tmp_path):
    mgr = theme_manager()
    mgr.load(tmp_path / "settings.json")
    dialog = AppearanceSection()
    dialog.show()
    (tmp_path / "settings.json").mkdir()
    dialog.mode.setCurrentIndex(dialog.mode.findData("light"))
    assert mgr.active == Appearance()
    assert dialog.mode.currentData() == "dark" and dialog.error.isVisible()
    dialog.close()


@pytest.mark.parametrize("a,b", [([], {}), ("wrong", None), (None, "bad")])
def test_bad_keys(a, b):
    assert normalize(a, b) == Appearance()


def test_variants_have_readable_foreground_and_independent_status():
    def lum(h):
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(
            w * (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4)
            for w, x in zip((0.2126, 0.7152, 0.0722), c)
        )

    for mode in MODES:
        seen = set()
        for key in ACCENTS:
            p = palette_for(Appearance(mode, key))
            seen.add(p.ACCENT)
            for fg, bg in [
                (p.ACCENT_DARK, p.ACCENT),
                (p.FG_PRIMARY, p.BG_PRIMARY),
                (p.FG_SECONDARY, p.BG_SECONDARY),
                (p.ACCENT, p.BG_SECONDARY),
                (p.SUCCESS, p.BG_PRIMARY),
                (p.ERROR, p.BG_PRIMARY),
                (p.WARNING, p.BG_PRIMARY),
            ]:
                hi, lo = sorted([lum(fg), lum(bg)], reverse=True)
                assert (hi + 0.05) / (lo + 0.05) >= 4.5, (mode, key, fg, bg)
        assert len(seen) == len(ACCENTS)


def test_corrupt_profile_explains_recovery_without_rewriting(app, tmp_path):
    path = tmp_path / "settings.json"
    original = b'{"voice":'
    path.write_bytes(original)
    mgr = theme_manager()
    mgr.load(path)
    dialog = AppearanceSection()
    try:
        dialog.show()
        dialog.mode.setCurrentIndex(dialog.mode.findData("light"))
        assert mgr.active == Appearance()
        assert dialog.mode.currentData() == "dark"
        assert dialog.error.isVisible()
        assert "повреждён" in dialog.error.text()
        assert path.read_bytes() == original
    finally:
        dialog.close()
