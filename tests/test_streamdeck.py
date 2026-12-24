"""Tests for Stream Deck integration (Phase 4)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from lindoma.streamdeck import (
    StreamDeckManager,
    DeckLayout,
    DeckAction,
    DeckKeyState,
    DeckConnectionState,
    LAYOUTS,
    TOTAL_KEYS,
    DEFAULT_ROWS,
    DEFAULT_COLS,
    KEY_IMAGE_WIDTH,
    KEY_IMAGE_HEIGHT,
)


def test_constants():
    assert TOTAL_KEYS == 15
    assert DEFAULT_ROWS == 3
    assert DEFAULT_COLS == 5
    assert KEY_IMAGE_WIDTH == 280
    assert KEY_IMAGE_HEIGHT == 280


def test_deck_layouts():
    """Verify all presets have correct key count."""
    for layout in DeckLayout:
        assert len(LAYOUTS[layout]) == TOTAL_KEYS, f"{layout} has {len(LAYOUTS[layout])} keys"


def test_deck_action_enum():
    """Verify all DeckAction values exist."""
    actions = [a.value for a in DeckAction]
    assert "switch_scene" in actions
    assert "toggle_stream" in actions
    assert "speak_selected" in actions
    assert "queue_clear" in actions
    assert "open_settings" in actions


def test_deck_manager_init():
    """StreamDeckManager creates with correct defaults."""
    deck = StreamDeckManager()
    assert deck.host == "127.0.0.1"
    assert deck.port == 5250
    assert deck.connected is False
    assert deck._context is None
    assert len(deck.key_states) == 0


def test_apply_layout():
    """Apply a layout populates key states."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    assert len(deck.key_states) == 15
    assert all(k.key_index == i for i, k in enumerate(deck.key_states))
    assert deck.key_states[0].action == DeckAction.SWITCH_SCENE
    assert deck.key_states[5].action == DeckAction.TOGGLE_STREAM
    assert deck.key_states[10].action == DeckAction.PLAY_MEDIA


def test_apply_layout_tts():
    """TTS queue layout has correct actions."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.TTS_QUEUE)
    assert deck.key_states[0].action == DeckAction.SPEAK_SELECTED
    assert deck.key_states[5].action == DeckAction.QUEUE_CLEAR
    assert deck.key_states[10].action == DeckAction.SELECT_VOICE


def test_apply_layout_mixed():
    """Mixed layout has correct actions."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.MIXED)
    assert deck.key_states[0].action == DeckAction.SWITCH_SCENE
    assert deck.key_states[5].action == DeckAction.SPEAK_SELECTED
    assert deck.key_states[10].action == DeckAction.QUEUE_CLEAR


def test_set_key_image():
    """set_key_image returns False when not connected."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    assert deck.set_key_image(0, "/tmp/test.png") is False


def test_set_key_label():
    """set_key_label updates label."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    deck.set_key_label(0, "New Label")
    assert deck.key_states[0].label == "New Label"


def test_set_key_callback():
    """set_key_callback registers callbacks."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)

    async def handler(key):
        pass

    deck.set_key_callback(0, on_press=handler)
    assert deck.key_states[0].on_press is handler


def test_clear_key():
    """clear_key resets key to default."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    deck.set_key_label(0, "Custom")
    deck.key_states[0].image_path = "/tmp/img.png"
    deck.clear_key(0)
    assert deck.key_states[0].label == ""
    assert deck.key_states[0].image_path is None
    assert deck.key_states[0].action is None


def test_flash_key():
    """flash_key returns False when not connected."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    assert deck.flash_key(0) is False


def test_scene_label_update():
    """update_scene_label highlights active scene, dims others."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)
    deck.update_scene_label("3")  # scene 3 is active
    for key in deck.key_states:
        if key.action == DeckAction.SWITCH_SCENE:
            if str(key.param) == "3":
                assert key.label == f"▶ {key.param}", (
                    f"Active scene should have ▶ prefix, got: {key.label}"
                )
            else:
                assert key.label == f"  {key.param}", (
                    f"Inactive scene should have spaces, got: {key.label}"
                )


def test_queue_status_update():
    """update_queue_status updates queue labels."""
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.TTS_QUEUE)
    deck.update_queue_status(5, True)
    play_key = next(k for k in deck.key_states if k.action == DeckAction.QUEUE_PLAY)
    assert play_key is not None
    assert "Playing" in play_key.label


def test_connection_state():
    """DeckConnectionState has correct defaults."""
    state = DeckConnectionState()
    assert state.connected is False
    assert state.total_keys == 15
    assert state.device_type == ""


def test_key_state():
    """DeckKeyState creates correctly."""
    key = DeckKeyState(key_index=5, label="Test", action=DeckAction.SPEAK_SELECTED)
    assert key.key_index == 5
    assert key.label == "Test"
    assert key.action == DeckAction.SPEAK_SELECTED
    assert key.image_path is None


def test_layout_enum():
    """All layouts in DeckLayout exist."""
    assert DeckLayout.OBS_CONTROL in DeckLayout
    assert DeckLayout.TTS_QUEUE in DeckLayout
    assert DeckLayout.MIXED in DeckLayout


if __name__ == "__main__":
    test_constants()
    print("✓ test_constants")

    test_deck_layouts()
    print("✓ test_deck_layouts")

    test_deck_action_enum()
    print("✓ test_deck_action_enum")

    test_deck_manager_init()
    print("✓ test_deck_manager_init")

    test_apply_layout()
    print("✓ test_apply_layout")

    test_apply_layout_tts()
    print("✓ test_apply_layout_tts")

    test_apply_layout_mixed()
    print("✓ test_apply_layout_mixed")

    test_set_key_image()
    print("✓ test_set_key_image")

    test_set_key_label()
    print("✓ test_set_key_label")

    test_set_key_callback()
    print("✓ test_set_key_callback")

    test_clear_key()
    print("✓ test_clear_key")

    test_flash_key()
    print("✓ test_flash_key")

    test_scene_label_update()
    print("✓ test_scene_label_update")

    test_queue_status_update()
    print("✓ test_queue_status_update")

    test_connection_state()
    print("✓ test_connection_state")

    test_key_state()
    print("✓ test_key_state")

    test_layout_enum()
    print("✓ test_layout_enum")

    print("\n✓ All Stream Deck tests passed!")
