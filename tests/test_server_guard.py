"""Regression tests for the intended direct-loopback HTTP behavior."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from lindoma.core import server
from lindoma.core.server import (
    _host_allowed,
    _origin_trusted,
    _split_host_port,
    local_uvicorn_config,
    require_loopback_bind,
)


@pytest.mark.parametrize(
    ("authority", "expected"),
    [
        ("localhost:8080", ("localhost", 8080)),
        ("[::1]:8080", ("::1", 8080)),
        ("localhost", ("localhost", None)),
        ("localhost:abc", ("", None)),
    ],
)
def test_split_host_port(authority, expected):
    assert _split_host_port(authority) == expected


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "localhost:8080"])
def test_accept_loopback_host_literals(host):
    assert _host_allowed(host)


@pytest.mark.parametrize("host", ["192.168.0.12", "panel.lan", "testserver"])
def test_reject_other_hostnames_and_local_network_addresses(host):
    assert not _host_allowed(host)


def test_same_origin_considers_host_port_and_scheme():
    assert _origin_trusted("http://localhost:8080", "localhost:8080")
    assert _origin_trusted("http://localhost", "localhost")
    assert not _origin_trusted("http://localhost:9999", "localhost:8080")
    assert not _origin_trusted("https://localhost:8080", "localhost:8080")
    assert not _origin_trusted("null", "localhost:8080")


def test_lan_bind_is_disabled_and_no_proxy_headers(api_server):
    with pytest.raises(ValueError, match="only"):
        require_loopback_bind("0.0.0.0")
    config = local_uvicorn_config(api_server.app, "127.0.0.1", 8080)
    assert config.host == "127.0.0.1"
    assert config.proxy_headers is False
    assert config.ws == "none"


def test_normal_local_health_and_private_headers(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/docs").status_code == 404


def test_nonloopback_peer_is_refused(api_server):
    # A transport-level peer fixture, not a network request.
    with TestClient(
        api_server.app, base_url="http://127.0.0.1:8080", client=("192.168.1.2", 50000)
    ) as c:
        assert c.get("/api/health").status_code == 403


def test_local_peer_with_proxy_headers_is_refused(client):
    response = client.get("/api/health", headers={"Via": "1.1 development-proxy"})
    assert response.status_code == 403


def test_same_origin_local_json_is_accepted(client):
    response = client.post(
        "/api/speak",
        json={"text": "evening", "voice": "ru_RU-irina-medium"},
        headers={"Origin": "http://127.0.0.1:8080"},
    )
    assert response.status_code == 200


def test_unrelated_origin_is_refused_for_read_and_write(client):
    headers = {"Origin": "http://localhost:8081"}
    assert client.get("/api/health", headers=headers).status_code == 403
    assert client.post("/api/queue/clear", headers=headers).status_code == 403


def test_non_json_submission_is_not_accepted(client):
    response = client.post("/api/speak", content="hello", headers={"Content-Type": "text/plain"})
    assert response.status_code == 415


def test_ordinary_over_limit_json_never_enters_queue(client, monkeypatch):
    monkeypatch.setattr(server, "_MAX_BODY", 80)
    response = client.post("/api/speak", json={"text": "x" * 100, "voice": "ru_RU-irina-medium"})
    assert response.status_code == 413
    assert client.get("/api/queue").json() == []


def test_queue_metadata_only_and_expiry(client, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(server.time, "monotonic", lambda: now[0])
    assert (
        client.post(
            "/api/speak", json={"text": "ordinary note", "voice": "ru_RU-irina-medium"}
        ).status_code
        == 200
    )
    (first,) = client.get("/api/queue").json()
    assert first["text_length"] == len("ordinary note")
    assert "text" not in first
    now[0] = server._QUEUE_SECONDS + 1
    assert client.get("/api/queue").json() == []


def test_key_image_is_unavailable_without_calling_the_device(client, api_server, monkeypatch):
    def unexpected(*args):
        pytest.fail("HTTP should not reach the image setter")

    monkeypatch.setattr(api_server.deck, "set_key_image", unexpected)
    assert client.post("/deck/key-image", json={}).status_code == 501


@pytest.mark.asyncio
async def test_synthesis_timeout_retains_capacity_until_running_work_exits(api_server, monkeypatch):
    monkeypatch.setattr(server, "_MAX_SYNTH", 1)
    monkeypatch.setattr(server, "_SYNTH_SECONDS", 0.02)
    release = asyncio.Event()

    async def delayed(**kwargs):
        await release.wait()

    monkeypatch.setattr(api_server.instance_manager, "speak", delayed)
    transport = ASGITransport(app=api_server.app, client=("127.0.0.1", 50000))
    async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as c:
        body = {"voice": "ru_RU-irina-medium", "text": "ordinary note"}
        try:
            assert (await c.post("/instances/speak", json=body)).status_code == 504
            assert (await c.post("/instances/speak", json=body)).status_code == 503
        finally:
            release.set()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        assert not api_server._synthesis


def test_unregistered_piper_is_rejected(client):
    for route in ("/api/speak", "/instances/speak"):
        response = client.post(route, json={"text": "test", "voice": "legacy", "source": "piper"})
        assert response.status_code == 422
