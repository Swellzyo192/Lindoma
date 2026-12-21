"""Comprehensive tests for APIServer HTTP routes (Block 2)."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from lindoma import __version__
from lindoma.tts import InstanceState


# ============================================================
# Core API Routes
# ============================================================

class TestHealthEndpoint:
    """Tests for /api/health endpoint."""

    def test_health_returns_ok(self, client):
        """Health endpoint should return status ok."""
        response = client.get("/api/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert "version" in data
        assert data["version"] == __version__
        assert "queue_size" in data


class TestVoicesEndpoint:
    """Tests for /api/voices endpoints."""

    def test_list_all_voices(self, client):
        """List all voices should return non-empty list."""
        response = client.get("/api/voices")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) > 0

    def test_voice_fields(self, client):
        """Each voice should have required fields."""
        response = client.get("/api/voices")
        data = response.json()
        if data:
            voice = data[0]
            assert "id" in voice
            assert "name" in voice
            assert "language" in voice
            assert "source" in voice
            assert "quality" in voice
            assert "is_favorite" in voice

    def test_filter_voices_by_language(self, client):
        """Filter voices by language should return matching voices."""
        # Test with en-US
        response = client.get("/api/voices/en-US")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        for voice in data:
            assert voice["language"] == "en-US"

    def test_filter_empty_language(self, client):
        """Filter by non-existent language returns empty list."""
        response = client.get("/api/voices/xx-ZZ")
        assert response.status_code == 200
        data = response.json()
        assert data == []


class TestSpeakEndpoint:
    """Tests for /api/speak endpoint."""

    def test_speak_basic(self, client):
        """Basic speak request should queue text."""
        response = client.post("/api/speak", json={
            "text": "Hello world",
            "voice": "en-US-AriaNeural",
            "volume": 1.0,
            "priority": "normal"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "queued"
        assert "request_id" in data
        assert "message" in data

    def test_speak_with_all_params(self, client):
        """Speak with all optional params."""
        response = client.post("/api/speak", json={
            "text": "Full params test",
            "voice": "ru-RU-DmitryNeural",
            "volume": 0.5,
            "priority": "high"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "queued"

    def test_speak_invalid_priority(self, client):
        """Speak with invalid priority should fail."""
        response = client.post("/api/speak", json={
            "text": "test",
            "voice": "en-US-AriaNeural",
            "priority": "critical"
        })
        assert response.status_code == 422  # Pydantic validation

    def test_speak_empty_text(self, client):
        """Speak with empty text should fail validation."""
        response = client.post("/api/speak", json={
            "text": "",
            "voice": "en-US-AriaNeural"
        })
        assert response.status_code == 422


class TestQueueEndpoints:
    """Tests for /api/queue endpoints."""

    def test_get_empty_queue(self, client):
        """Empty queue should return empty list."""
        response = client.get("/api/queue")
        assert response.status_code == 200
        assert response.json() == []

    def test_queue_after_speak(self, client):
        """Queue should grow after speak."""
        client.post("/api/speak", json={
            "text": "test1", "voice": "en-US-AriaNeural"
        })
        response = client.get("/api/queue")
        data = response.json()
        assert len(data) == 1
        assert data[0]["status"] == "queued"

    def test_get_current_queue(self, client):
        """Current queue item should be None when idle."""
        response = client.get("/api/queue/current")
        assert response.status_code == 200
        assert response.json() is None

    def test_pause_queue(self, client):
        """Pause should return paused status."""
        response = client.post("/api/queue/pause")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "paused"

    def test_resume_queue(self, client):
        """Resume should return resumed status."""
        response = client.post("/api/queue/resume")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "resumed"

    def test_clear_queue(self, client):
        """Clear should empty the queue."""
        client.post("/api/speak", json={
            "text": "test", "voice": "en-US-AriaNeural"
        })
        response = client.post("/api/queue/clear")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "cleared"
        # Queue should now be empty
        q = client.get("/api/queue").json()
        assert q == []

    def test_skip_empty_queue(self, client):
        """Skip on empty queue returns idle."""
        response = client.post("/api/queue/skip")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "idle"


class TestSettingsEndpoints:
    """Tests for /api/settings endpoints."""

    def test_get_default_settings(self, client):
        """Default settings should have volume=1.0."""
        response = client.get("/api/settings")
        assert response.status_code == 200
        data = response.json()
        assert data["default_volume"] == 1.0
        assert "default_language" in data
        assert "default_source" in data

    def test_update_settings_volume(self, client):
        """Update volume should persist."""
        response = client.post("/api/settings", json={
            "default_volume": 0.75
        })
        assert response.status_code == 200
        data = response.json()
        assert data["default_volume"] == 0.75

    def test_update_settings_language(self, client):
        """Update language should persist."""
        response = client.post("/api/settings", json={
            "language": "en-US"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["default_language"] == "en-US"

    def test_update_multiple_settings(self, client):
        """Update multiple settings at once."""
        response = client.post("/api/settings", json={
            "default_volume": 0.5,
            "language": "ru-RU",
            "source": "edge"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["default_volume"] == 0.5
        assert data["default_language"] == "ru-RU"
        assert data["default_source"] == "edge"

    def test_update_settings_invalid_volume(self, client):
        """Invalid volume should be rejected."""
        response = client.post("/api/settings", json={
            "default_volume": 1.5
        })
        assert response.status_code == 422


class TestPreviewEndpoint:
    """Tests for /api/preview endpoint."""

    def test_preview_basic(self, client):
        """Preview should return preview status."""
        response = client.post("/api/preview", json={
            "text": "Preview text",
            "voice": "en-US-AriaNeural"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "preview"
        assert data["voice_id"] == "en-US-AriaNeural"
        assert data["text_length"] == len("Preview text")
        assert "text" not in data


class TestStatsEndpoint:
    """Tests for /api/stats endpoint."""

    def test_stats_basic(self, client):
        """Stats should contain queue and settings info."""
        response = client.get("/api/stats")
        assert response.status_code == 200
        data = response.json()
        assert "queue_size" in data
        assert "current" in data
        assert "settings" in data
        assert "registered_voices" in data


# ============================================================
# OBS Routes
# ============================================================

class TestOBSStatusEndpoints:
    """Tests for /obs/status endpoints."""

    def test_obs_status_html(self, client):
        """OBS status should return HTML."""
        response = client.get("/obs/status")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")

    def test_obs_status_json(self, client):
        """OBS JSON status should contain connection info."""
        response = client.get("/obs/status/json")
        assert response.status_code == 200
        data = response.json()
        assert "connected" in data
        assert "current_scene" in data
        assert "scenes" in data


class TestOBSConnectEndpoints:
    """Tests for /obs/connect and /obs/disconnect."""

    def test_obs_connect(self, client, api_server):
        """Connect should attempt OBS connection."""
        with patch.object(api_server.obs, 'connect', new_callable=AsyncMock) as mock:
            mock.return_value = True
            response = client.post("/obs/connect")
            assert response.status_code == 200
            data = response.json()
            assert "connected" in data

    def test_obs_disconnect(self, client):
        """Disconnect should return connected=False."""
        response = client.post("/obs/disconnect")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is False


class TestOBSSpeakEndpoint:
    """Tests for /obs/speak endpoint."""

    def test_obs_speak(self, client):
        """OBS speak should queue text."""
        response = client.post("/obs/speak", json={
            "text": "OBS test",
            "voice": "en-US-AriaNeural"
        })
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "queued"


class TestOBSSceneEndpoints:
    """Tests for /obs/scene endpoints."""

    def test_current_scene_not_connected(self, client):
        """Current scene should be None when not connected."""
        response = client.get("/obs/scene/current")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is False
        assert data["scene"] is None

    def test_switch_scene_no_scene(self, client):
        """Switch scene without name should fail."""
        response = client.post("/obs/scene", json={})
        assert response.status_code == 400


# ============================================================
# Stream Deck Routes
# ============================================================

class TestDeckStatusEndpoint:
    """Tests for /deck/status endpoint."""

    def test_deck_status(self, client):
        """Deck status should contain device info."""
        response = client.get("/deck/status")
        assert response.status_code == 200
        data = response.json()
        assert "connected" in data
        assert "device" in data


class TestDeckLayoutEndpoints:
    """Tests for /deck/layout endpoints."""

    def test_get_layout(self, client):
        """Get layout should return layout info."""
        response = client.get("/deck/layout")
        assert response.status_code == 200
        data = response.json()
        assert "layout" in data
        assert "keys" in data

    def test_switch_layout_valid(self, client):
        """Switch to valid layout should work."""
        response = client.post("/deck/layout/switch", json={"layout": "mixed"})
        assert response.status_code == 200
        data = response.json()
        assert "layout" in data

    def test_switch_layout_invalid(self, client):
        """Switch to invalid layout should fail."""
        response = client.post("/deck/layout/switch", json={"layout": "nonexistent"})
        assert response.status_code == 400


class TestDeckKeyEndpoints:
    """Tests for /deck/key-* endpoints."""

    def test_flash_key(self, client):
        """Flash returns the result for a key in the configured layout."""
        assert client.post("/deck/layout/switch", json={"layout": "mixed"}).status_code == 200
        response = client.post("/deck/flash", json={"key": 0, "times": 1})
        assert response.status_code == 200
        data = response.json()
        assert "ok" in data

    def test_key_label(self, client, api_server):
        """Set a label on a configured key."""
        assert client.post("/deck/layout/switch", json={"layout": "mixed"}).status_code == 200
        with patch.object(api_server.deck, 'set_key_label') as mock:
            response = client.post("/deck/key-label", json={"key": 0, "label": "Test"})
            assert response.status_code == 200
            data = response.json()
            assert data["ok"] is True
            assert data["label"] == "Test"

    def test_get_keys(self, client):
        """Get keys should return key list."""
        response = client.get("/deck/keys")
        assert response.status_code == 200
        data = response.json()
        assert "keys" in data


# ============================================================
# Instance Management Routes
# ============================================================

class TestInstanceRoutes:
    """Tests for /instances routes (core API layer)."""

    def test_list_instances(self, client):
        """List instances should return empty list."""
        response = client.get("/instances")
        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_available_instances(self, client):
        """Available instances should show count."""
        response = client.get("/instances/available")
        assert response.status_code == 200
        data = response.json()
        assert "count" in data
        assert "instances" in data

    def test_create_instance(self, client):
        """Create instance should succeed."""
        response = client.post("/instances/create", json={
            "name": "test-inst",
            "voice_id": "en-US-AriaNeural",
            "source": "edge"
        })
        assert response.status_code == 200
        data = response.json()
        assert "id" in data

    def test_create_instance_invalid_source(self, client):
        """Create with invalid source should fail."""
        response = client.post("/instances/create", json={
            "name": "test",
            "voice_id": "en-US-AriaNeural",
            "source": "invalid"
        })
        assert response.status_code == 422

    def test_get_instance_not_found(self, client):
        """Get non-existent instance should return 404."""
        response = client.get("/instances/nonexistent-id")
        assert response.status_code == 404

    def test_delete_instance_not_found(self, client):
        """Delete non-existent instance should return 404."""
        response = client.delete("/instances/nonexistent-id")
        assert response.status_code == 404


# ============================================================
# Error Handling
# ============================================================

class TestErrorHandling:
    """Tests for server error handling."""

    def test_404_unknown_route(self, client):
        """Unknown route should return 404."""
        response = client.get("/unknown/path")
        assert response.status_code == 404

    def test_health_content_type(self, client):
        """Health should return JSON."""
        response = client.get("/api/health")
        assert "application/json" in response.headers.get("content-type", "")
