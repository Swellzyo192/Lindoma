"""A damaged settings file must not enable an external request."""
from unittest.mock import patch

import pytest
from lindoma import user_paths
from lindoma.core import privacy, community_transport, model_transport, twitch_auth
from lindoma.tts.edge_engine import EdgeTTSEngine


@pytest.mark.parametrize("raw", [b"{", b"[]", b"\xff", b'{"privacy":null}',
    b'{"privacy":{"offline":"true"}}', b'{"privacy":{"offline":1}}',
    b'{"privacy":{"refresh_edge_on_start":1}}'])
def test_invalid_privacy_cannot_send_to_engine_or_model_hosts(raw, monkeypatch):
    path = user_paths.current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    monkeypatch.setenv("LINDOMA_EDGE_CATALOG_REFRESH", "1")
    # Exercise public engine/transfer entry points. All potential network paths
    # are replaced with mocks; there is no socket or native inference.
    engine = EdgeTTSEngine()
    with patch.object(engine, "_stream_mp3", return_value=b"synthetic mp3") as speech, \
         patch.object(engine, "_mp3_to_wav", return_value=b"synthetic wav"), \
         patch("edge_tts.list_voices") as catalog, \
         patch.object(community_transport, "PublicTLS") as connection, \
         patch.object(model_transport, "open_trusted") as artifacts, \
         patch.object(twitch_auth, "_refresh_request") as refresh:
        with pytest.raises(PermissionError, match="settings.json"):
            engine.speak("synthetic marker", "en-US-AriaNeural")
        assert privacy.offline_enabled()
        assert not privacy.edge_refresh_enabled()
        with pytest.raises(PermissionError):
            engine.refresh_voices()
        with pytest.raises(PermissionError):
            community_transport.transfer("https://example.com/catalog", None, limit=32, hosts={"example.com"})
        with pytest.raises(PermissionError):
            model_transport.stream_artifact("https://example.com/model", path.parent / "staged", origins=frozenset({"example.com"}))
        with pytest.raises(PermissionError):
            twitch_auth._post_refresh({})
        for boundary in (speech, catalog, connection, artifacts, refresh):
            boundary.assert_not_called()
    assert path.read_bytes() == raw
    assert not (path.parent / "staged").exists()


def test_missing_settings_and_repaired_settings_still_enable_explicit_network_actions(monkeypatch):
    path = user_paths.current().settings_file
    assert not path.exists()
    privacy.require_network()
    assert not privacy.edge_refresh_enabled()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{", encoding="utf-8")
    with pytest.raises(PermissionError):
        privacy.require_network()
    with pytest.raises(OSError):
        privacy.save_option("offline", False)
    assert path.read_text(encoding="utf-8") == "{"
    path.write_text('{"privacy":{"offline":false,"refresh_edge_on_start":true}}', encoding="utf-8")
    monkeypatch.setenv("LINDOMA_EDGE_CATALOG_REFRESH", "")
    privacy.require_network()
    assert privacy.edge_refresh_enabled()


def test_invalid_privacy_is_visible_and_recovers_on_reopening_settings():
    from PyQt6.QtWidgets import QCheckBox, QLabel
    from lindoma.ui.appearance import AppearanceDialog
    path = user_paths.current().settings_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"privacy":null}', encoding="utf-8")
    dialog = AppearanceDialog()
    try:
        box = dialog.findChild(QCheckBox, "offline")
        assert box.isChecked() and not box.isEnabled()
        assert any("settings.json" in label.text() for label in dialog.findChildren(QLabel))
        assert path.read_text(encoding="utf-8") == '{"privacy":null}'
    finally:
        dialog.close()
    path.write_text('{"privacy":{"offline":false}}', encoding="utf-8")
    repaired = AppearanceDialog()
    try:
        box = repaired.findChild(QCheckBox, "offline")
        assert not box.isChecked() and box.isEnabled()
        box.click()
        assert privacy.offline_enabled()
    finally:
        repaired.close()
