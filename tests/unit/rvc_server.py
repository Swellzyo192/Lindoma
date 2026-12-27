"""A fake RVC server with the interface of Simple RVC API."""

from __future__ import annotations

import io
import json
import threading
import wave
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Self

from typing_extensions import override

if TYPE_CHECKING:
    from socket import socket
    from types import TracebackType

MODEL_ID = "0123456789ab"


def make_wav(
    seconds: float = 1.0, *, rate: int = 16000, channels: int = 1, level: int = 1
) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(level.to_bytes(2, "little") * int(seconds * rate) * channels)
    return output.getvalue()


class RvcServer:
    """Answers with ``reply``; ``hold`` keeps every conversion running."""

    def __init__(self) -> None:
        self.status = 200
        self.reply = make_wav(rate=40000, level=2)
        self.models: object = {
            "models": [{"model_id": MODEL_ID, "loaded_model": "C:\\voices\\Мой голос.pth"}]
        }
        self.requests: list[tuple[str, bytes]] = []
        self.headers: dict[str, str] = {}
        self.free = threading.Event()
        self.free.set()
        self._http = _Http(("127.0.0.1", 0), partial(_Handler, self))
        self.port = self._http.server_port

    def hold(self) -> None:
        self.free.clear()

    def close(self) -> None:
        self.free.set()
        self._http.shutdown()
        self._http.server_close()

    def __enter__(self) -> Self:
        threading.Thread(target=self._http.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()


class _Http(ThreadingHTTPServer):
    @override
    def handle_error(self, request: object, client_address: object) -> None:
        """Stay silent when the app closes the connection."""
        del request, client_address


class _Handler(BaseHTTPRequestHandler):
    def __init__(
        self, rvc: RvcServer, request: socket, client_address: tuple[str, int], server: _Http
    ) -> None:
        self._rvc = rvc
        super().__init__(request, client_address, server)

    def do_GET(self) -> None:
        self._send(json.dumps(self._rvc.models).encode())

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self._rvc.headers = dict(self.headers)
        self._rvc.requests.append((self.path, body))
        self._rvc.free.wait(10)
        self._send(self._rvc.reply)

    def _send(self, body: bytes) -> None:
        self.send_response(self._rvc.status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Location", "/redirected")
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *args: object) -> None:
        return
