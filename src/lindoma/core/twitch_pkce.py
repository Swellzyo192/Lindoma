"""Browser sign-in to Twitch: authorization code with PKCE and a loopback callback.

https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/ lets an application of
the Public type use this flow without a client secret.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import socket
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer, ThreadingMixIn
from typing import TYPE_CHECKING, cast
from urllib.parse import parse_qs, urlencode, urlsplit

from typing_extensions import override

from .twitch_auth import SignInError, SignInFailure, request_token

if TYPE_CHECKING:
    from collections.abc import Callable

# Twitch application "Lindoma Auth", type Public: the id is not a secret and has none.
PROJECT_CLIENT_ID = "wjvdh6i3njwhdq9sahhh9nganmxovd"
SCOPE = "user:read:chat"
AUTHORIZE_URL = "https://id.twitch.tv/oauth2/authorize"
SIGN_IN_SECONDS = 180
# Registered in the Twitch console, so neither the port nor the path can vary.
_PORT = 17843
_PATH = "/lindoma/oauth/callback"
REDIRECT_URI = f"http://localhost:{_PORT}{_PATH}"
_PAGE = "Вкладку можно закрыть и вернуться в Lindoma. / You may close this tab."


class _CallbackServer(ThreadingMixIn, TCPServer):
    """Loopback server that keeps the first answer carrying our ``state``."""

    daemon_threads = True
    # On Windows this option would let another process share the port.
    allow_reuse_address = os.name != "nt"
    timeout = 0.5

    def __init__(self, state: str) -> None:
        self.state = state
        self.answer: dict[str, list[str]] | None = None
        super().__init__(("127.0.0.1", _PORT), _CallbackHandler)

    @override
    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows only
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def read_answer(self, target: str, hosts: list[str]) -> dict[str, list[str]] | None:
        """Return the query of a callback that belongs to this sign-in."""
        parts = urlsplit(target)
        query = parse_qs(parts.query)
        state = "".join(query.get("state", []))
        expected = (
            parts.path == _PATH
            and hosts == [f"localhost:{_PORT}"]
            and secrets.compare_digest(state.encode(), self.state.encode())
        )
        return query if expected else None


class _CallbackHandler(BaseHTTPRequestHandler):
    timeout = 3

    def do_GET(self) -> None:
        server = cast("_CallbackServer", self.server)
        answer = server.read_answer(self.path, self.headers.get_all("Host", []))
        self.send_response(HTTPStatus.OK if answer else HTTPStatus.BAD_REQUEST)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(_PAGE.encode() if answer else b"Bad request")
        if server.answer is None:
            server.answer = answer

    @override
    def log_message(self, format: str, *args: object) -> None:
        """Keep the authorization code in the request line out of stderr."""


def _authorize_url(client_id: str, state: str, verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="),
        "code_challenge_method": "S256",
        # Without it Twitch silently reuses the account of the last sign-in.
        "force_verify": "true",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _wait_for_answer(server: _CallbackServer) -> dict[str, list[str]]:
    deadline = time.monotonic() + SIGN_IN_SECONDS
    while server.answer is None:
        if time.monotonic() >= deadline:
            raise SignInError(SignInFailure.EXPIRED)
        server.handle_request()
    return server.answer


def sign_in(client_id: str, open_url: Callable[[str], None]) -> dict[str, object]:
    """Send the user to Twitch through ``open_url`` and return the token response."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    try:
        server = _CallbackServer(state)
    except OSError:
        raise SignInError(SignInFailure.CALLBACK_UNAVAILABLE) from None
    with server:
        open_url(_authorize_url(client_id, state, verifier))
        answer = _wait_for_answer(server)
    if "error" in answer:
        denied = answer["error"] == ["access_denied"]
        raise SignInError(SignInFailure.DENIED if denied else SignInFailure.REJECTED)
    codes = answer.get("code", [])
    if len(codes) != 1:
        raise SignInError(SignInFailure.REJECTED)
    return request_token(
        {
            "client_id": client_id,
            "grant_type": "authorization_code",
            "code": codes[0],
            "code_verifier": verifier,
            "redirect_uri": REDIRECT_URI,
        }
    )
