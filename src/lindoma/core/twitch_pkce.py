"""Public-client Twitch authorization. No external callback service or client secret."""

from __future__ import annotations

import asyncio
import base64
import errno
import hashlib
import hmac
import json
import re
import secrets
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit

# Release configuration: only the app owner's public Client ID belongs here.
PROJECT_CLIENT_ID = (
    "wjvdh6i3njwhdq9sahhh9nganmxovd"  # pragma: allowlist secret -- public Twitch app identifier
)
PORT = 17843
PATH = "/lindoma/oauth/callback"
REDIRECT_URI = f"http://localhost:{PORT}{PATH}"
AUTHORIZE = "https://id.twitch.tv/oauth2/authorize"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TIMEOUT = 180
_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_URLSAFE43 = re.compile(r"[A-Za-z0-9_-]{43}")
_CODE = re.compile(r"[A-Za-z0-9._~-]{1,512}")


class FlowError(Exception):
    """Only public reason codes travel to the user interface."""


def _b64(data: bytes):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def authorize_url(client_id, state, verifier):
    if not isinstance(client_id, str) or not _CLIENT_ID.fullmatch(client_id):
        raise FlowError("client_invalid")
    return (
        AUTHORIZE
        + "?"
        + urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "scope": "user:read:chat",
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": _b64(hashlib.sha256(verifier.encode("ascii")).digest()),
                "force_verify": "true",
            }
        )
    )


def is_authorize_url(url, expected_client_id):
    """Allow only the exact Twitch PKCE envelope before opening a helper-provided URL."""
    if (
        not isinstance(url, str)
        or len(url) > 2500
        or not url.isascii()
        or any(ord(c) < 33 or ord(c) > 126 for c in url)
    ):
        return False
    if not isinstance(expected_client_id, str) or not _CLIENT_ID.fullmatch(expected_client_id):
        return False
    try:
        split = urlsplit(url)
        if (split.scheme, split.netloc, split.path, split.fragment) != (
            "https",
            "id.twitch.tv",
            "/oauth2/authorize",
            "",
        ):
            return False
        pairs = parse_qsl(
            split.query, strict_parsing=True, keep_blank_values=True, max_num_fields=8
        )
        q = dict(pairs)
        return bool(
            len(pairs) == len(q) == 8
            and q.get("response_type") == "code"
            and q.get("client_id") == expected_client_id
            and q.get("scope") == "user:read:chat"
            and q.get("redirect_uri") == REDIRECT_URI
            and q.get("code_challenge_method") == "S256"
            and q.get("force_verify") == "true"
            and _URLSAFE43.fullmatch(q.get("state", ""))
            and _URLSAFE43.fullmatch(q.get("code_challenge", ""))
        )
    except (ValueError, TypeError):
        return False


def _parse_callback(raw, state):
    if len(raw) > 8192 or not raw.endswith(b"\r\n\r\n"):
        return None
    try:
        lines = raw[:-4].decode("ascii").split("\r\n")
        method, target, version = lines[0].split(" ")
        if (
            method != "GET"
            or version not in ("HTTP/1.1", "HTTP/1.0")
            or len(target) > 2048
            or not target.startswith(PATH + "?")
            or "#" in target
        ):
            return None
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if not sep or not re.fullmatch(r"[a-zA-Z0-9-]+", name):
                return None
            name = name.lower()
            if name in headers and name in {"host", "content-length", "transfer-encoding"}:
                return None
            headers[name] = value.strip()
        if (
            headers.get("host", "").lower() != f"localhost:{PORT}"
            or "transfer-encoding" in headers
            or headers.get("content-length", "0") != "0"
        ):
            return None
        pairs = parse_qsl(
            target.split("?", 1)[1], strict_parsing=True, keep_blank_values=True, max_num_fields=5
        )
        q = dict(pairs)
        candidate = q.get("state", "")
        if (
            len(q) != len(pairs)
            or not candidate.isascii()
            or not hmac.compare_digest(state, candidate)
            or q.keys() - {"code", "scope", "state", "error", "error_description"}
        ):
            return None
        if "error" in q and "code" not in q:
            return ("error", "denied" if q["error"] == "access_denied" else "validation")
        code = q.get("code", "")
        if "error" not in q and _CODE.fullmatch(code):
            return "code", code
    except (ValueError, UnicodeError):
        pass
    return None


async def wait_for_code(client_id, verifier, publish):
    state = secrets.token_urlsafe(32)
    url = authorize_url(client_id, state, verifier)
    result = asyncio.get_running_loop().create_future()
    servers, clients = [], set()
    claimed = False

    async def serve(reader, writer):
        nonlocal claimed
        winner = None
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3)
            parsed = _parse_callback(raw, state)
            if result.done() or claimed:
                parsed = None
            good = parsed is not None
            if good:
                claimed = True
                winner = parsed
            body = (
                b"You may close this tab and return to Lindoma."
                if good
                else b"Request not accepted."
            )
            writer.write(
                (b"HTTP/1.1 200 OK" if good else b"HTTP/1.1 400 Bad Request")
                + b"\r\nContent-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\n"
                b"Referrer-Policy: no-referrer\r\nContent-Security-Policy: default-src 'none'\r\n"
                b"Connection: close\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\n\r\n"
                + body
            )
            await asyncio.wait_for(writer.drain(), 1)
        except (
            OSError,
            ValueError,
            TimeoutError,
            asyncio.LimitOverrunError,
            asyncio.IncompleteReadError,
        ):
            pass
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1)
            except (OSError, TimeoutError):
                pass
            finally:
                if winner is not None and not result.done():
                    result.set_result(winner)

    def accept(reader, writer):
        peer = writer.get_extra_info("peername")
        if (
            result.done()
            or claimed
            or len(clients) >= 8
            or not peer
            or peer[0] not in {"127.0.0.1", "::1"}
        ):
            writer.close()
            return
        task = asyncio.create_task(serve(reader, writer))
        clients.add(task)
        task.add_done_callback(clients.discard)

    try:
        for family, addr in [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]:
            sock = None
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    # POSIX only, for TIME_WAIT; never enable SO_REUSEPORT.
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind((addr, PORT))
                sock.setblocking(False)
                server = await asyncio.start_server(accept, sock=sock, backlog=8, limit=8192)
                servers.append(server)
                sock = None
            except OSError as exc:
                if family == socket.AF_INET6 and exc.errno in {
                    errno.EAFNOSUPPORT,
                    errno.EADDRNOTAVAIL,
                    errno.EPROTONOSUPPORT,
                    10047,
                    10049,
                }:
                    continue
                raise FlowError("callback_unavailable") from None
            finally:
                if sock is not None:
                    sock.close()
        publish(url, TIMEOUT)
        try:
            kind, value = await asyncio.wait_for(result, TIMEOUT)
        except TimeoutError:
            raise FlowError("expired") from None
        if kind == "error":
            raise FlowError(value)
        return value
    finally:
        for server in servers:
            server.close()
        await asyncio.gather(*(s.wait_closed() for s in servers))
        pending = list(clients)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def exchange(client_id, code, verifier):
    import httpx

    data = {
        "client_id": client_id,
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": REDIRECT_URI,
    }
    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10) as client:
            async with client.stream(
                "POST", TOKEN_URL, data=data, headers={"Accept-Encoding": "identity"}
            ) as response:
                if response.status_code in {400, 401, 403}:
                    raise FlowError("validation")
                if response.status_code != 200:
                    raise FlowError("network")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise FlowError("invalid_response")
                raw = bytearray()
                async for part in response.aiter_raw(chunk_size=4096):
                    if len(raw) + len(part) > 32768:
                        raise FlowError("invalid_response")
                    raw.extend(part)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("token_type", "").lower() != "bearer":
            raise FlowError("invalid_response")
        return payload
    except (httpx.HTTPError, OSError):
        raise FlowError("network") from None
    except (ValueError, TypeError, AttributeError, RecursionError):
        raise FlowError("invalid_response") from None
