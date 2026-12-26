"""Small HTTPS reader for *explicitly chosen*, public voice catalogues only.

No ambient proxy, cookies, Authorization or client certificate. TLS validates the
original DNS name, but the socket connects to the already checked numeric peer.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from typing import cast
from urllib.parse import SplitResult
from typing_extensions import override

from .model_transport import CancelCheck

import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

_HOST = re.compile(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")


def url_parts(url: object, *, query: bool=False) -> SplitResult:
    if (not isinstance(url, str) or not url.isascii() or not 1 <= len(url) <= (8192 if query else 2048)
            or any(ord(c) < 33 or ord(c) == 127 or c == '\\' for c in url)):
        raise ValueError("Нужна публичная HTTPS-ссылка без учётных данных.")
    p = urlsplit(url)
    if (p.scheme != "https" or not _HOST.fullmatch(p.hostname or "")
            or p.username is not None or p.password is not None or p.port not in (443, None)
            or p.fragment or (p.query and not query)):
        raise ValueError("Нужна публичная HTTPS-ссылка без пароля, токена или параметров.")
    return p


def public_ip(value: str | bytes | int) -> bool:
    ip = ipaddress.ip_address(value)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not getattr(ip, 'ipv4_mapped', None) and not getattr(ip, 'sixtofour', None)
            and not getattr(ip, 'teredo', None)
            and not (ip.version == 6 and ip in ipaddress.ip_network("64:ff9b::/96")))


class PublicTLS(http.client.HTTPSConnection):
    _context: ssl.SSLContext

    @override
    def connect(self) -> None:
        peers = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        if not peers or any(not public_ip(peer[4][0]) for peer in peers):
            raise ValueError("Локальные и служебные сетевые адреса запрещены.")
        # IPv6 may be advertised on an IPv4-only connection. Try validated
        # peers within one shared deadline, never resolving the hostname again.
        deadline = time.monotonic() + cast(float, self.timeout)
        last_error = None
        for family, typ, proto, _, addr in peers[:8]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock = socket.socket(family, typ, proto)
            try:
                sock.settimeout(min(remaining, 5))
                sock.connect(addr)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                self.sock.settimeout(cast(float, self.timeout))
                return
            except ssl.SSLError:
                sock.close()
                raise
            except OSError as exc:
                sock.close()
                last_error = exc
        raise OSError("Не удалось подключиться к публичному серверу.") from last_error



def transfer(url: str, write: Callable[[bytes], object], *, limit: int, hosts: Collection[str | None], check: CancelCheck=lambda: None, progress: Callable[[int], None]=lambda n: None,
             allow_query: bool=False, expected: int | None=None) -> str:
    """Bounded GET with same-origin (or explicit HF CDN) redirects. No credentials."""
    from lindoma.core.privacy import require_network
    require_network()
    deadline = time.monotonic() + (30 if limit < 8 * 1024**2 else 240)
    for hop in range(4):
        check()
        p = url_parts(url, query=allow_query or hop > 0)
        if p.hostname not in hosts:
            raise ValueError("Переход на другой хост не разрешён.")
        conn = PublicTLS(cast(str, p.hostname), timeout=10, context=ssl.create_default_context())
        try:
            conn.request("GET", (p.path or "/") + ("?" + p.query if p.query else ""),
                         headers={"Accept-Encoding": "identity", "User-Agent": "Lindoma-Catalog/1"})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise ValueError("Некорректное перенаправление.")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ValueError(f"Сервер каталога ответил HTTP {response.status}.")
            if response.getheader("Content-Encoding","identity").lower() != "identity":
                raise ValueError("Сжатый сетевой ответ не поддерживается.")
            raw_length = response.getheader("Content-Length")
            declared = int(raw_length) if raw_length is not None else None
            if declared is not None:
                if not 0 < declared <= limit or (expected is not None and declared != expected):
                    raise ValueError("Размер файла не совпадает с заявленным.")
            n = 0
            while True:
                check()
                if time.monotonic() > deadline:
                    raise TimeoutError("Превышено время загрузки.")
                buf = response.read1(min(65536, limit-n+1))
                if not buf:
                    break
                n += len(buf)
                if n > limit:
                    raise ValueError("Файл превышает лимит.")
                write(buf)
                progress(n)
            if not n or (declared is not None and n != declared) or (expected is not None and n != expected):
                raise ValueError("Получен неполный файл.")
            return url
        finally:
            conn.close()
    raise ValueError("Слишком много перенаправлений.")
