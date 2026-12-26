"""Shared test fixtures for Lindoma."""
import os
import sys

import pytest
from pathlib import Path

# The portable build leaves dist/Lindoma-Portable/src first on a global
# PYTHONPATH; without this, the imports below would resolve to that build copy
# instead of the source tree under test. Pin the repo src ahead of it so the
# suite always exercises the source, not a build artifact.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from lindoma.voices import VoiceRegistry
from lindoma.core.server import APIServer


@pytest.fixture(scope="session", autouse=True)
def _one_qapplication():
    """Keep one QApplication alive for the whole run, as the real app does.

    When a test's own instance is garbage collected, PyQt also deletes every
    unparented QObject, including module-level signal buses used by later tests.
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PyQt6.QtWidgets import QApplication
    except ImportError:
        yield None
        return
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _delete_windows(_one_qapplication):
    """Delete the windows that a test has left.

    Otherwise the garbage collector does it at any moment. Inside a slot of a child widget
    that is an error in the slot, and PyQt aborts the process.
    """
    yield
    if _one_qapplication is None:
        return
    from PyQt6.QtCore import QEvent

    for window in _one_qapplication.topLevelWidgets():
        window.deleteLater()
    _one_qapplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may open a real browser window (twitch.tv/activate et al.)."""
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *args, **kwargs: True)
    try:
        from PyQt6.QtGui import QDesktopServices
    except ImportError:
        return

    def opened(_url: object) -> bool:
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", opened)


@pytest.fixture(autouse=True)
def _stable_gui_language(monkeypatch, request):
    """Existing UI assertions use Russian explicitly, independent of the test host."""
    if request.node.path.name == "test_interface_language.py":
        return
    try:
        from PyQt6 import QtWidgets  # noqa: F401
    except ImportError:
        return
    from lindoma.ui import i18n
    monkeypatch.setattr(i18n, "system_language", lambda: "ru")
    monkeypatch.setattr(i18n, "_active", "ru")
    monkeypatch.setattr(i18n, "_choice", "system")
    monkeypatch.setattr(i18n, "_path", None)


@pytest.fixture(autouse=True)
def _hermetic_env(tmp_path_factory, monkeypatch, request):
    """Isolate every test from the real .env and shell credentials.

    ``load_env_file()`` searches the cwd and the repository root, so both
    are neutralised here:

    - the process cwd is switched to an empty directory, and
      ``lindoma.core.env._repo_root`` points at another empty directory —
      ``load_env_file()`` can never pick up a developer's real ``.env``;
    - all ``LINDOMA_*`` environment variables are cleared for the duration
      of the test (monkeypatch restores them on teardown).
    """
    from lindoma.core import env as env_mod

    from lindoma import user_paths

    empty_root = tmp_path_factory.mktemp("no-env-here")
    monkeypatch.setattr(user_paths, "_CURRENT", user_paths.UserDataPaths(root=empty_root, portable=True))
    # apply_user_paths() rebinds these module constants for the whole process;
    # registering them here restores them after a test that calls it.
    from lindoma.core import audio_devices, message_filters, voice_downloader, voice_settings

    isolated = user_paths.current()
    for module in (audio_devices, message_filters, voice_settings):
        monkeypatch.setattr(module, "SETTINGS_PATH", isolated.settings_file)
    monkeypatch.setattr(voice_downloader, "PIPER_CACHE_DIR", isolated.piper_cache_dir)
    monkeypatch.setattr(voice_downloader, "PREVIEWS_DIR", isolated.previews_dir)
    monkeypatch.setattr(voice_downloader, "CONFIG_DIR", isolated.config_dir)
    monkeypatch.setattr(voice_downloader, "VOICE_INDEX_COPY", isolated.voice_index_file)
    monkeypatch.setattr(env_mod, "_repo_root", lambda: empty_root)
    monkeypatch.chdir(empty_root)
    for key in [k for k in os.environ if k.startswith("LINDOMA_")]:
        monkeypatch.delenv(key, raising=False)
    if not (request.node.get_closest_marker("network") and request.config.getoption("--run-network")):
        monkeypatch.setenv("LINDOMA_EDGE_CATALOG_REFRESH", "0")


@pytest.fixture
def test_cache(tmp_path) -> Path:
    """Create a temporary cache directory for VoiceRegistry."""
    return tmp_path / "lindoma" / "cache"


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
    return TestClient(api_server.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 50000))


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
