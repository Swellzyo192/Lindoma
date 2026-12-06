"""Shared test fixtures for VoxForge."""
import pytest
from pathlib import Path
from voxforge.voices import VoiceRegistry
from voxforge.core.server import APIServer


@pytest.fixture
def test_cache(tmp_path) -> Path:
    """Create a temporary cache directory for VoiceRegistry."""
    return tmp_path / "voxforge" / "cache"


@pytest.fixture
def sample_voice_data():
    """Sample voice data for testing."""
    return [
        {
            "id": "en-US-AriaNeural",
            "name": "AriaNeural",
            "language": "en-US",
            "language_name": "English (United States)",
            "source": "edge",
            "quality": "neural",
            "gender": "female",
            "is_local": False,
            "popularity": 95,
            "download_size_mb": 0,
        },
        {
            "id": "en-US-GuyNeural",
            "name": "GuyNeural",
            "language": "en-US",
            "language_name": "English (United States)",
            "source": "edge",
            "quality": "neural",
            "gender": "male",
            "is_local": False,
            "popularity": 70,
            "download_size_mb": 0,
        },
        {
            "id": "ru-RU-DmitryNeural",
            "name": "DmitryNeural",
            "language": "ru-RU",
            "language_name": "Russian (Russia)",
            "source": "edge",
            "quality": "neural",
            "gender": "male",
            "is_local": False,
            "popularity": 60,
            "download_size_mb": 0,
        },
        {
            "id": "ru_RU-surfer_male",
            "name": "Surfer",
            "language": "ru-RU",
            "language_name": "Russian (Russia)",
            "source": "piper",
            "quality": "standard",
            "gender": "male",
            "is_local": True,
            "popularity": 40,
            "download_size_mb": 50,
        },
        {
            "id": "en-US-JennyNeural",
            "name": "JennyNeural",
            "language": "en-US",
            "language_name": "English (United States)",
            "source": "edge",
            "quality": "neural",
            "gender": "female",
            "is_local": False,
            "popularity": 90,
            "download_size_mb": 0,
        },
    ]


@pytest.fixture
def api_server(test_cache):
    """Create an APIServer instance with a test VoiceRegistry."""
    registry = VoiceRegistry(cache_dir=str(test_cache))
    server = APIServer(
        registry=registry,
        obs_config={"host": "127.0.0.1", "port": 4455, "password": "", "auto_triggers": False},
        deck_config={"host": "127.0.0.1", "port": 5250, "auto_start": False},
    )
    return server


@pytest.fixture
def client(api_server):
    """Create a FastAPI test client for the API server."""
    from fastapi.testclient import TestClient
    return TestClient(api_server.app)


def pytest_addoption(parser):
    parser.addoption(
        "--run-network",
        action="store_true",
        default=False,
        help="run tests marked 'network' (real HTTP requests)",
    )


def pytest_collection_modifyitems(config, items):
    """Skip @pytest.mark.network tests unless --run-network is given."""
    if config.getoption("--run-network"):
        return
    skip_network = pytest.mark.skip(reason="network test — run with --run-network")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip_network)
