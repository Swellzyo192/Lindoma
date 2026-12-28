"""StreamDeckActionHandler keeps the dependencies it is given."""

from lindoma.streamdeck import StreamDeckManager
from lindoma.streamdeck.actions import StreamDeckActionHandler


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
        voice_registry=MockRegistry(),
    )
    assert handler.tts is not None
    assert handler.registry is not None
