from __future__ import annotations

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from lindoma.core.mention_speech import MentionSettings, load
from lindoma.ui.mention_settings import MentionSection


def test_all_modes_and_custom_preview() -> None:
    section = MentionSection()
    section.show()
    assert section.mode.count() == 5
    assert section.prefix.isHidden()
    section.mode.setCurrentIndex(section.mode.findData("custom"))
    section.prefix.setText("Ответ для")
    assert section.prefix.isVisible()
    assert "Ответ для Alex" in section.preview.text()
    section.save_button.click()
    assert load() == MentionSettings("custom", "Ответ для")
    section.mode.setCurrentIndex(section.mode.findData("legacy"))
    assert section.prefix.isHidden()
    assert "Собака Alex" in section.preview.text()
    section.close()
