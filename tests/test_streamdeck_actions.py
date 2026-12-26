"""Tests for Stream Deck action handler (Phase 4)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from lindoma.streamdeck.actions import StreamDeckActionHandler
from lindoma.streamdeck import StreamDeckManager, DeckLayout


def test_handler_init():
    """Handler initializes without errors."""
    class MockObs:
        pass
    handler = StreamDeckActionHandler(deck=StreamDeckManager(), obs_connection=MockObs())
    assert handler.deck is not None
    assert handler.obs is not None
    assert handler.api_base == "http://127.0.0.1:8080"
    print("✓ test_handler_init")


def test_handler_custom_api_base():
    """Custom API base URL is respected."""
    class MockObs:
        pass
    handler = StreamDeckActionHandler(
        deck=StreamDeckManager(),
        obs_connection=MockObs(),
        api_base_url="http://127.0.0.1:9090"
    )
    assert handler.api_base == "http://127.0.0.1:9090"
    print("✓ test_handler_custom_api_base")


def test_handler_trims_api_base():
    """Trailing slash is stripped from API base."""
    class MockObs:
        pass
    handler = StreamDeckActionHandler(
        deck=StreamDeckManager(),
        obs_connection=MockObs(),
        api_base_url="http://127.0.0.1:9090/"
    )
    assert handler.api_base == "http://127.0.0.1:9090"
    print("✓ test_handler_trims_api_base")


def test_register_all_maps_all_observations():
    """_register_all maps every action in OBS_CONTROL layout."""
    class MockObs:
        pass
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.OBS_CONTROL)

    handler = StreamDeckActionHandler(deck=deck, obs_connection=MockObs())

    # Verify callbacks were set for every key with an action
    mapped = sum(1 for k in deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15, f"Expected 15 mapped actions, got {mapped}"
    print("✓ test_register_all_maps_all_observations")


def test_register_all_tts_layout():
    """TTS queue layout gets all callbacks."""
    class MockObs:
        pass
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.TTS_QUEUE)

    handler = StreamDeckActionHandler(deck=deck, obs_connection=MockObs())

    mapped = sum(1 for k in deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15, f"Expected 15 mapped actions, got {mapped}"
    print("✓ test_register_all_tts_layout")


def test_register_all_mixed_layout():
    """Mixed layout gets all callbacks."""
    class MockObs:
        pass
    deck = StreamDeckManager()
    deck.apply_layout(DeckLayout.MIXED)

    handler = StreamDeckActionHandler(deck=deck, obs_connection=MockObs())

    mapped = sum(1 for k in deck.key_states if k.action and k.on_press is not None)
    assert mapped == 15, f"Expected 15 mapped actions, got {mapped}"
    print("✓ test_register_all_mixed_layout")


def test_handler_with_no_obs():
    """Handler works without OBS connection."""
    deck = StreamDeckManager()
    handler = StreamDeckActionHandler(deck=deck)
    assert handler.obs is None
    print("✓ test_handler_with_no_obs")


def test_handler_with_all_optional_deps():
    """Handler accepts all optional dependencies."""
    class MockObs:
        pass
    class MockTTS:
        pass
    class MockRegistry:
        pass

    handler = StreamDeckActionHandler(
        deck=StreamDeckManager(),
        obs_connection=MockObs(),
        tts_engine=MockTTS(),
        voice_registry=MockRegistry()
    )
    assert handler.tts is not None
    assert handler.registry is not None
    print("✓ test_handler_with_all_optional_deps")


if __name__ == "__main__":
    test_handler_init()
    test_handler_custom_api_base()
    test_handler_trims_api_base()
    test_register_all_maps_all_observations()
    test_register_all_tts_layout()
    test_register_all_mixed_layout()
    test_handler_with_no_obs()
    test_handler_with_all_optional_deps()

    print("\n✓ All action handler tests passed!")


def test_hostname_is_not_a_numeric_loopback_origin():
    handler = StreamDeckActionHandler(deck=StreamDeckManager(), api_base_url="http://localhost:9090")
    assert handler.api_base is None
