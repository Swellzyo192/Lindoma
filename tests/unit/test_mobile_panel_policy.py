"""Keep the mobile UI's reviewed CSP and inert rendering policy in sync."""

from __future__ import annotations

import base64
import hashlib
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

PANEL = Path(__file__).resolve().parents[2] / "src/lindoma/ui/static/mobile-panel.html"


class PanelMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.policy = {}
        self.inline = []
        self.remote = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("http-equiv", "").lower() == "content-security-policy":
            self.policy = {
                name: set(tokens)
                for directive in values["content"].split(";")
                for name, *tokens in [directive.split()]
            }
        self.inline.extend(key for key in values if key.startswith("on") or key == "style")
        self.remote.extend(
            value
            for key, value in attrs
            if key in {"href", "src"} and value and not value.startswith(("/", "#"))
        )


def test_document_pins_exact_inline_code_and_styles_and_disables_other_origins():
    markup = PANEL.read_text(encoding="utf-8")
    parser = PanelMarkup()
    parser.feed(markup)
    assert parser.policy["default-src"] == {"'none'"}
    assert parser.policy["connect-src"] == {"'self'"}
    assert parser.policy["base-uri"] == {"'none'"}
    assert parser.policy["form-action"] == {"'none'"}
    assert not parser.inline
    assert not parser.remote
    for tag in ("script", "style"):
        [body] = re.findall(rf"<{tag}>(.*?)</{tag}>", markup, flags=re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert parser.policy[f"{tag}-src"] == {f"'sha256-{digest}'"}


def test_panel_uses_inert_rendering_and_relative_requests():
    script = re.search(
        r"<script>(.*?)</script>",
        PANEL.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )[1]
    assert "mode: 'same-origin'" in script
    assert "redirect: 'error'" in script
    assert "if (!response.ok)" in script
    assert "request('/api/health')" in script
    assert "info.replaceChildren(" in script
    assert "node.textContent = String(text)" in script
    for disallowed in ("innerHTML", "document.write", "localStorage", "http://", "https://"):
        assert disallowed not in script


def test_panel_script_parses(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not available for the JavaScript syntax check")
    script = re.search(
        r"<script>(.*?)</script>",
        PANEL.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )[1]
    name = tmp_path / "panel.js"
    name.write_text(script, encoding="utf-8")
    subprocess.run([node, "--check", str(name)], check=True)


def test_server_serves_the_panel(client: TestClient) -> None:
    response = client.get("/mobile/panel")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == PANEL.read_text(encoding="utf-8")


def test_accessible_navigation_and_zoom():
    html = PANEL.read_text(encoding="utf-8")
    assert 'name="viewport"' in html
    assert "user-scalable=no" not in html and "maximum-scale=" not in html
    assert ":focus-visible" in html and "prefers-reduced-motion" in html
    assert all(f'for="{field}"' in html for field in ("speakText", "voiceSelect", "volumeSlider"))
    assert 'role="status" aria-live="polite"' in html


def test_all_panel_action_listeners(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    script = Path(__file__).resolve().parents[1] / "mobile_panel_controls.cjs"
    subprocess.run([node, str(script)], cwd=tmp_path, check=True, timeout=15)
