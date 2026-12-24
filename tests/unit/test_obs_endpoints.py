"""Tests for OBS /obs/* HTTP endpoints."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lindoma.core.server import APIServer
from lindoma.voices.registry import VoiceRegistry


@pytest.fixture
def server(test_cache):
    """Create a test API server with a fresh registry."""
    registry = VoiceRegistry(test_cache)
    server = APIServer(registry)
    server.obs._connected = True

    async def _true(*a, **k):
        return True

    server.obs.trigger_hotkey = _true
    server.obs.switch_scene = _true
    return server


@pytest.fixture
def client(server):
    """Create a test client for the API server."""
    return TestClient(server.app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 50000))


# ─── /obs/status ───────────────────────────────────────────────


class TestObsStatus:
    def test_returns_html(self, client):
        resp = client.get("/obs/status")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]

    def test_contains_queue_structure(self, client):
        resp = client.get("/obs/status")
        html = resp.text
        assert "Now Speaking" in html
        assert "Queue (" in html
        assert "status-dot" in html

    def test_contains_api_urls(self, client):
        resp = client.get("/obs/status")
        assert "/api/queue" in resp.text
        assert "/api/queue/current" in resp.text
        assert "/api/voices" in resp.text

    def test_contains_auto_refresh(self, client):
        resp = client.get("/obs/status")
        assert "setInterval" in resp.text
        assert "REFRESH_MS" in resp.text


# ─── /obs/speak ────────────────────────────────────────────────


class TestObsSpeak:
    def test_posts_to_queue(self, client):
        data = json.dumps(
            {
                "text": "OBS test message",
                "voice": "en-US-AriaNeural",
                "volume": 0.8,
                "priority": "high",
            }
        ).encode()
        resp = client.post("/obs/speak", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "queued"
        assert "request_id" in body

    def test_queue_size_increases(self, client):
        data = json.dumps(
            {
                "text": "OBS test",
                "voice": "en-US-AriaNeural",
            }
        ).encode()
        resp = client.post("/obs/speak", data=data, headers={"Content-Type": "application/json"})
        body = resp.json()
        assert "OBS speak queued" in body["message"]

    def test_minimal_fields(self, client):
        data = json.dumps(
            {
                "text": "Minimal",
                "voice": "en-US-AriaNeural",
            }
        ).encode()
        resp = client.post("/obs/speak", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 200


# ─── /obs/hotkey ───────────────────────────────────────────────


class TestObsHotkey:
    def test_triggers_hotkey(self, client):
        data = json.dumps({"hotkey": "MyHotkey"})
        resp = client.post("/obs/hotkey", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "triggered"
        assert body["hotkey"] == "MyHotkey"

    def test_missing_hotkey_returns_400(self, client):
        data = json.dumps({})
        resp = client.post("/obs/hotkey", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 400

    def test_empty_hotkey_returns_400(self, client):
        data = json.dumps({"hotkey": ""})
        resp = client.post("/obs/hotkey", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 400


# ─── /obs/scene ────────────────────────────────────────────────


class TestObsScene:
    def test_get_current_scene(self, client):
        resp = client.get("/obs/scene/current")
        assert resp.status_code == 200
        body = resp.json()
        assert "scene" in body
        assert "connected" in body

    def test_switch_scene(self, client):
        data = json.dumps({"scene": "TestScene"})
        resp = client.post("/obs/scene", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "switched"
        assert body["scene"] == "TestScene"

    def test_missing_scene_returns_400(self, client):
        data = json.dumps({})
        resp = client.post("/obs/scene", data=data, headers={"Content-Type": "application/json"})
        assert resp.status_code == 400
