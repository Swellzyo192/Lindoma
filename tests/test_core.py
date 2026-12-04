"""Basic tests for VoxForge core components."""

import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def test_voice_model():
    """Test Voice dataclass creation."""
    from voxforge.voices.model import (
        Voice, VoiceSource, VoiceQuality, VoiceGender, VoiceFilter
    )
    
    voice = Voice(
        id="test-voice",
        name="Test Voice",
        source=VoiceSource.EDGE,
        language="en",
        language_name="English",
        quality=VoiceQuality.NEURAL,
        gender=VoiceGender.FEMALE,
        is_local=False,
    )
    
    assert voice.id == "test-voice"
    assert voice.is_cloud == True
    assert voice.popularity >= 0  # Should be >= 0


def test_voice_filter():
    """Test VoiceFilter dataclass."""
    from voxforge.voices.model import VoiceFilter
    
    f = VoiceFilter(language="ru", source="edge", sort="popularity")
    assert f.language == "ru"
    assert f.sort == "popularity"


def test_hardware_scanner():
    """Test HardwareScanner basics."""
    from voxforge.hardware.scanner import HardwareScanner, HardwareProfile
    
    scanner = HardwareScanner()
    
    # These should not raise
    cores = HardwareScanner._cpu_cores()
    assert cores >= 1
    
    ram = HardwareScanner._ram_total()
    assert ram >= 0  # May be 0 if psutil not available


def test_piper_engine():
    """Test Piper engine basic structure."""
    from voxforge.tts.piper_engine import PiperEngine, PIPER_VOICES
    
    engine = PiperEngine()
    
    # Check engine properties
    assert engine.id == "piper"
    assert engine.name == "Piper (local)"
    assert engine.is_cloud == False
    assert engine.cpu_impact == "low"
    
    # Check voice list structure
    voices = engine.list_voices()
    assert len(voices) > 0
    assert voices[0].source.value == "piper"


def test_edge_engine():
    """Test Edge engine basic structure."""
    from voxforge.tts.edge_engine import EdgeTTSEngine
    
    engine = EdgeTTSEngine()
    
    assert engine.id == "edge"
    assert engine.name == "edge-tts"
    assert engine.is_cloud == True
    assert engine.cpu_impact == "none"


def test_kokoro_engine():
    """Test Kokoro engine basic structure."""
    from voxforge.tts.kokoro_engine import KokoroEngine, KOKORO_VOICES
    
    engine = KokoroEngine()
    
    assert engine.id == "kokoro"
    assert engine.name == "Kokoro (local)"
    assert engine.is_cloud == False
    assert engine.cpu_impact == "medium"


def test_voice_registry():
    """Test VoiceRegistry basic operations."""
    from voxforge.voices.registry import VoiceRegistry
    from voxforge.voices.model import VoiceFilter
    
    registry = VoiceRegistry()
    
    # Should have voices from all engines
    voices = registry.get_all_voices()
    assert len(voices) > 0
    
    # Filter by language
    ru_voices = registry.get_voices_by_language("ru")
    assert all(v.language == "ru" for v in ru_voices)
    
    # Filter by source
    edge_voices = registry.get_voices_by_source(registry.available_sources[0] if registry.available_sources else None)
    # Should have edge voices


if __name__ == "__main__":
    test_voice_model()
    print("✓ test_voice_model passed")
    
    test_voice_filter()
    print("✓ test_voice_filter passed")
    
    test_hardware_scanner()
    print("✓ test_hardware_scanner passed")
    
    test_piper_engine()
    print("✓ test_piper_engine passed")
    
    test_edge_engine()
    print("✓ test_edge_engine passed")
    
    test_kokoro_engine()
    print("✓ test_kokoro_engine passed")
    
    test_voice_registry()
    print("✓ test_voice_registry passed")
    
    print("\n✓ All tests passed!")
