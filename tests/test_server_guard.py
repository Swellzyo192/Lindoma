"""G6 / M1 - Origin/Host allowlist guard regression tests.

Covers the plan's regression set:
  - Origin with a non-standard port            -> 4xx
  - Origin: null                               -> 4xx
  - Host: localhost.evil.example               -> 4xx
  - 0.0.0.0 mode with matching Origin+Host     -> 4xx (DNS rebinding)
  - no Origin + Host localhost                 -> 200 (curl/panel not broken)
  - IPv6 [::1]                                 -> ok
Plus the pure helper unit tests for the allowlist/origin logic.
"""
import pytest

from lindoma.core.server import (
    APIServer,
    _DEFAULT_ALLOWED_HOSTS,
    _MUTATING_METHODS,
    _host_allowed,
    _origin_trusted,
    _split_host_port,
)


# ---------------------------------------------------------------------------
# Pure helper unit tests
# ---------------------------------------------------------------------------

class TestSplitHostPort:
    def test_host_port(self):
        assert _split_host_port("localhost:8080") == ("localhost", 8080)

    def test_ipv6_with_port(self):
        assert _split_host_port("[::1]:8080") == ("::1", 8080)

    def test_ipv6_bare(self):
        assert _split_host_port("[::1]") == ("::1", None)

    def test_bare_host(self):
        assert _split_host_port("localhost") == ("localhost", None)

    def test_empty(self):
        assert _split_host_port("") == ("", None)

    def test_bad_port_falls_back_to_none(self):
        assert _split_host_port("localhost:abc") == ("localhost", None)


class TestHostAllowed:
    ALLOWED = {"localhost", "testserver"}
    LOCAL = set()

    @pytest.mark.parametrize("host", [
        "127.0.0.1", "127.0.0.1:8080",
        "[::1]", "[::1]:8080", "::1",
        "localhost", "localhost:8080", "testserver",
        "192.168.0.13", "192.168.0.13:8080",
        "10.0.0.5", "172.16.1.1", "169.254.1.1",
    ])
    def test_allowed(self, host):
        assert _host_allowed(host, self.ALLOWED, self.LOCAL) is True

    @pytest.mark.parametrize("host", [
        "evil.com", "evil.com:8080",
        "localhost.evil.example", "sub.localhost.evil.example",
        "example.org", "",
        "8.8.8.8",  # public IP: not loopback/private/local
    ])
    def test_rejected(self, host):
        assert _host_allowed(host, self.ALLOWED, self.LOCAL) is False

    def test_configured_name_allowed(self):
        assert _host_allowed("panel.lan", {"panel.lan"}, set()) is True

    def test_local_ip_membership_allowed(self):
        # A public-looking IP explicitly listed as local is still trusted.
        assert _host_allowed("203.0.113.9:8080", set(), {"203.0.113.9"}) is True


class TestOriginTrusted:
    def test_matching_host_port(self):
        assert _origin_trusted("http://localhost:8080", "localhost:8080") is True

    def test_different_port(self):
        assert _origin_trusted("http://localhost:9999", "localhost:8080") is False

    def test_null_origin(self):
        assert _origin_trusted("null", "localhost:8080") is False

    def test_empty_origin(self):
        assert _origin_trusted("", "localhost:8080") is False

    def test_https_not_trusted(self):
        # Server is plain HTTP; an https origin is foreign.
        assert _origin_trusted("https://localhost:8080", "localhost:8080") is False

    def test_foreign_host(self):
        assert _origin_trusted("http://evil.com:8080", "localhost:8080") is False

    def test_default_port_normalisation(self):
        # Origin without an explicit port (80) matches a Host without a port.
        assert _origin_trusted("http://localhost", "localhost") is True


# ---------------------------------------------------------------------------
# End-to-end guard behaviour through the FastAPI app
# ---------------------------------------------------------------------------

class TestGuardEndpoints:
    def test_get_localhost_ok(self, client):
        r = client.get("/api/health", headers={"Host": "localhost:8080"})
        assert r.status_code == 200

    def test_get_ipv6_loopback_ok(self, client):
        r = client.get("/api/health", headers={"Host": "[::1]:8080"})
        assert r.status_code == 200

    def test_get_foreign_host_403(self, client):
        r = client.get("/api/health", headers={"Host": "evil.com"})
        assert r.status_code == 403

    def test_get_localhost_evil_subdomain_403(self, client):
        r = client.get("/api/health", headers={"Host": "localhost.evil.example"})
        assert r.status_code == 403

    def test_post_no_origin_localhost_ok(self, client):
        # curl / same-origin panel: no Origin, trusted Host -> allowed.
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "localhost:8080"})
        assert r.status_code == 200

    def test_post_matching_origin_ok(self, client):
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "localhost:8080",
                                 "Origin": "http://localhost:8080"})
        assert r.status_code == 200

    def test_post_foreign_origin_403(self, client):
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "localhost:8080",
                                 "Origin": "http://evil.com"})
        assert r.status_code == 403

    def test_post_origin_nonstandard_port_403(self, client):
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "localhost:8080",
                                 "Origin": "http://localhost:9999"})
        assert r.status_code == 403

    def test_post_null_origin_403(self, client):
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "localhost:8080", "Origin": "null"})
        assert r.status_code == 403

    def test_put_foreign_origin_403(self, client):
        # PUT is mutating too — the guard rejects before the route runs.
        r = client.put("/instances/none",
                       json={"volume": 0.5},
                       headers={"Host": "localhost:8080",
                                "Origin": "http://evil.com"})
        assert r.status_code == 403

    def test_delete_foreign_origin_403(self, client):
        r = client.delete("/instances/none",
                          headers={"Host": "localhost:8080",
                                   "Origin": "http://evil.com"})
        assert r.status_code == 403

    def test_get_foreign_origin_still_ok(self, client):
        # GET is not mutating: a foreign Origin does not block it (Host does).
        r = client.get("/api/health",
                       headers={"Host": "localhost:8080",
                                "Origin": "http://evil.com"})
        assert r.status_code == 200

    def test_dns_rebinding_matching_origin_host_403(self, client):
        # 0.0.0.0 mode / DNS rebinding: attacker domain resolves to the server,
        # browser sends Host and Origin both = evil.com. Origin matches Host, but
        # the Host allowlist still rejects it (matching Origin+Host is not enough).
        r = client.post("/api/speak",
                        json={"text": "hi", "voice": "v"},
                        headers={"Host": "evil.com:8080",
                                 "Origin": "http://evil.com:8080"})
        assert r.status_code == 403


class TestGuardConstants:
    def test_mutating_methods(self):
        assert _MUTATING_METHODS == {"POST", "PUT", "PATCH", "DELETE"}

    def test_default_allowed_hosts(self):
        assert "localhost" in _DEFAULT_ALLOWED_HOSTS
        assert "testserver" in _DEFAULT_ALLOWED_HOSTS