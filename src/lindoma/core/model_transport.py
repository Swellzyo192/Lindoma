"""Small bounded HTTPS transport and cache helpers for trusted model assets."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import shutil
import socket
import ssl
import stat
import threading
import time
from functools import partial
from http.client import HTTPException, HTTPResponse, HTTPSConnection
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    BaseHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from typing_extensions import override

from lindoma.core.privacy import require_network

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

MIB = 1024 * 1024
MAX_MODEL_BYTES = 500 * 1024 * 1024
READ_TIMEOUT = 15
FILE_DEADLINE = 180
MIN_BYTES_PER_SECOND = 128 * 1024
RETRY_DELAYS = (1.0, 3.0)
_BUSY_STATUSES = {408, 429, 500, 502, 503, 504}
_WRONG_SIZE = (
    "размер файла не совпал с ожидаемым.",
    "the file size does not match the expected one.",
)
CHUNK_SIZE = 64 * 1024
_MAX_ADDRESSES = 4
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_PUBLISH_LOCK = threading.RLock()
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{device}{i}" for device in ("COM", "LPT") for i in range(1, 10)
}

PIPER_ORIGINS = frozenset(
    {
        "huggingface.co",
        "cdn-lfs.huggingface.co",
        "cdn-lfs.hf.co",
        "cdn-lfs-us-1.hf.co",
        "cdn-lfs-eu-1.hf.co",
        "cas-bridge.xethub.hf.co",
        "us.aws.cdn.hf.co",
        "eu.aws.cdn.hf.co",
    }
)
KOKORO_ORIGINS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)


class DownloadError(RuntimeError):
    """The upstream transfer or artifact did not pass validation."""

    def __init__(self, russian: str, english: str) -> None:
        super().__init__(russian)
        self.english = english


class TransientDownloadError(DownloadError):
    """The connection failed; the same request can succeed later."""


def checked_cache_path(cache_dir: Path, filename: str) -> Path:
    """Reject an unsafe filename or cache leaf; the caller owns the cache root.

    Ancestors may contain OS profile redirects, but the selected cache directory
    and its model files must not themselves be symlinks. Check existing files
    with lstat so a dangling link is rejected as well.
    """
    if (
        not _SEGMENT.fullmatch(filename)
        or filename.split(".", maxsplit=1)[0].upper() in _WINDOWS_RESERVED
    ):
        raise ValueError(f"Invalid model cache filename: {filename!r}")
    if cache_dir.is_symlink():
        raise ValueError("The model cache directory must not be a symlink")
    path = cache_dir / filename
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(mode):
            raise ValueError("A model cache entry must be a regular file")
    if path.resolve().parent != cache_dir.resolve():
        raise ValueError("A model cache entry must stay in the model directory")
    return path


# Unchanged files are hashed once per process.
_digests: dict[tuple[Path, tuple[int, ...]], str] = {}


def _version(path: Path) -> tuple[Path, tuple[int, ...]]:
    info = path.stat()
    return path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def matches_digest(path: Path, size: int, sha256: str) -> bool:
    """Check the content of a model file. Call it before the file is loaded."""
    version = _version(path)
    if version[1][2] != size:
        return False
    if version not in _digests:
        with path.open("rb") as stream:
            _digests[version] = hashlib.file_digest(stream, "sha256").hexdigest()
    return _digests[version] == sha256


def looks_installed(path: Path, size: int, sha256: str) -> bool:
    """Check the size only; a digest counts when ``matches_digest`` has read the file."""
    version = _version(path)
    return version[1][2] == size and _digests.get(version, sha256) == sha256


def ensure_https_origin(url: str, origins: frozenset[str]) -> None:
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme == "https"
            and parts.hostname in origins
            and parts.port in (None, 443)
            and parts.username is None
            and parts.password is None
            and not parts.fragment
            and not any(ch.isspace() or ord(ch) < 32 for ch in url)
        )
    except ValueError:
        valid = False
    if not valid:
        # Signed CDN redirect URLs may embed credentials: do not log them.
        reason = (
            "сервер отправил на неизвестный адрес.",
            "the server redirected to an unknown address.",
        )
        raise DownloadError(*reason)


class TrustedModelRedirect(HTTPRedirectHandler):
    """Check all redirect hops before urllib follows them."""

    max_redirections = 4
    max_repeats = 2

    def __init__(self, origins: frozenset[str]):
        self.origins = origins

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ensure_https_origin(newurl, self.origins)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _connection_error(exc: Exception, host: str) -> DownloadError:
    """Name the reason without the URL: a redirected one can carry a signature."""
    reason = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return DownloadError(
            f"сертификат сервера {host} не прошёл проверку. "
            "Проверьте дату на компьютере и антивирус.",
            f"the certificate of {host} did not pass the check. "
            "Check the date on the computer and the antivirus.",
        )
    if isinstance(reason, socket.gaierror):
        return TransientDownloadError(
            f"адрес {host} не найден. Проверьте интернет и DNS.",
            f"the address {host} is not found. Check the internet and DNS.",
        )
    if isinstance(reason, TimeoutError):
        return TransientDownloadError(
            f"сервер {host} не ответил вовремя.", f"{host} did not answer in time."
        )
    if isinstance(reason, (ConnectionError, HTTPException)):
        return TransientDownloadError(
            f"соединение с {host} прервано.", f"the connection to {host} was broken."
        )
    return DownloadError(
        f"нет соединения с {host}. Проверьте интернет и прокси.",
        f"no connection to {host}. Check the internet and the proxy.",
    )


def _status_error(status: int, host: str) -> DownloadError:
    error = TransientDownloadError if status in _BUSY_STATUSES else DownloadError
    return error(
        f"сервер {host} ответил ошибкой {status}.", f"{host} answered with the error {status}."
    )


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):  # it can carry a private IPv4 address
        carried = ipaddress.IPv4Address(ip.packed[-4:]) if ip in _NAT64 else ip.ipv4_mapped
        ip = carried or ip
    return ip.is_global and not ip.is_multicast


def _connect_to_public(host: str, port: int, timeout: float | None) -> socket.socket:
    """Connect to an address that was checked, without a second DNS request."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [str(entry[4][0]) for entry in found]
    if not all(_is_public(address) for address in addresses):
        reason = (
            f"{host} находится в локальной сети, такие адреса запрещены.",
            f"{host} is in a local network, such addresses are not allowed.",
        )
        raise DownloadError(*reason)
    error: OSError = socket.gaierror(f"no address of {host}")
    for address in addresses[:_MAX_ADDRESSES]:
        try:
            return socket.create_connection((address, port), timeout)
        except OSError as exc:
            error = exc
    raise error


class _PublicConnection(HTTPSConnection):
    @override
    def connect(self) -> None:
        connection = _connect_to_public(self.host, self.port, self.timeout)
        context = ssl.create_default_context()
        self.sock = context.wrap_socket(connection, server_hostname=self.host)


class _PublicHTTPS(HTTPSHandler):
    @override
    def https_open(self, req: Request) -> HTTPResponse:
        return self.do_open(_PublicConnection, req)


def open_public(url: str) -> HTTPResponse:
    """Open the site of a user. A proxy would hide the address, so it is not used."""
    host = urlsplit(url).hostname or ""
    return open_trusted(url, frozenset({host}), ProxyHandler({}), _PublicHTTPS())


def open_trusted(url: str, origins: frozenset[str], *handlers: BaseHandler) -> HTTPResponse:
    """Open HTTPS with timeout, trusted redirects, and default cert verification."""
    require_network()
    host = urlsplit(url).hostname or ""
    try:
        return build_opener(TrustedModelRedirect(origins), *handlers).open(
            url, timeout=READ_TIMEOUT
        )
    except HTTPError as exc:
        raise _status_error(exc.code, host) from None
    except (OSError, HTTPException) as exc:
        raise _connection_error(exc, host) from None


class _Artifact(NamedTuple):
    host: str
    max_bytes: int
    size: int | None
    sha256: str | None


def _total_size(response: HTTPResponse, artifact: _Artifact) -> int | None:
    """Compare the announced length with the expected one."""
    declared = getattr(response, "headers", {}).get("Content-Length")
    if declared is None:
        return artifact.size
    if (
        not str(declared).isdecimal()
        or not 0 < int(declared) <= artifact.max_bytes
        or artifact.size not in (None, int(declared))
    ):
        raise DownloadError(*_WRONG_SIZE)
    return int(declared)


def _chunks(
    response: HTTPResponse, host: str, deadline: float, check_cancelled: Callable[[], None]
) -> Iterator[bytes]:
    # read1 returns after one underlying read instead of waiting for a full chunk from a slow
    # server.
    read = getattr(response, "read1", None) or response.read
    while True:
        check_cancelled()
        try:
            chunk = read(CHUNK_SIZE)
        except (OSError, HTTPException) as exc:
            raise _connection_error(exc, host) from None
        check_cancelled()
        if time.monotonic() >= deadline:
            reason = ("загрузка идёт слишком медленно.", "the download is too slow.")
            raise DownloadError(*reason)
        if not chunk:
            return
        yield chunk


def _receive(
    response: HTTPResponse,
    destination: Path,
    artifact: _Artifact,
    on_progress: Callable[[float, float, float], None] | None,
    check_cancelled: Callable[[], None],
) -> int:
    total = _total_size(response, artifact)
    limit = total or artifact.max_bytes
    deadline = time.monotonic() + FILE_DEADLINE + limit / MIN_BYTES_PER_SECOND
    digest = hashlib.sha256()
    written = 0
    with destination.open("xb") as handle:
        for chunk in _chunks(response, artifact.host, deadline, check_cancelled):
            written += len(chunk)
            if written > limit:
                raise DownloadError(*_WRONG_SIZE)
            digest.update(chunk)
            handle.write(chunk)
            if on_progress is not None:
                on_progress(
                    100 * written / total if total else 0, written / MIB, (total or 0) / MIB
                )
    if not written or (total and written != total):
        reason = ("файл получен не полностью.", "the file is incomplete.")
        raise TransientDownloadError(*reason)
    if artifact.sha256 not in (None, digest.hexdigest()):
        reason = (
            "контрольная сумма файла не совпала с ожидаемой.",
            "the checksum of the file does not match the expected one.",
        )
        raise DownloadError(*reason)
    return written


def _pause(seconds: float, check_cancelled: Callable[[], None]) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        check_cancelled()
        time.sleep(0.05)


def stream_artifact(
    url: str,
    destination: Path,
    *,
    origins: frozenset[str],
    max_bytes: int = MAX_MODEL_BYTES,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    on_progress: Callable[[float, float, float], None] | None = None,
    url_opener: Callable[[str], HTTPResponse] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> int:
    """Check length/deadline/digest before a private staged file may be published."""
    require_network()
    ensure_https_origin(url, origins)
    artifact = _Artifact(urlsplit(url).hostname or "", max_bytes, expected_size, expected_sha256)

    def check() -> None:
        require_network()
        if check_cancelled is not None:
            check_cancelled()

    connect = url_opener or partial(open_trusted, origins=origins)

    def attempt() -> int:
        check()
        with connect(url) as response:
            return _receive(response, destination, artifact, on_progress, check)

    for delay in RETRY_DELAYS:
        try:
            return attempt()
        except TransientDownloadError:
            destination.unlink(missing_ok=True)
            _pause(delay, check)
    return attempt()


def publish_pair(first: Path, second: Path, first_dest: Path, second_dest: Path) -> None:
    """Publish a complete pair and restore the old first file on a write failure."""
    with _PUBLISH_LOCK:
        checked_cache_path(first_dest.parent, first_dest.name)
        checked_cache_path(second_dest.parent, second_dest.name)
        backup = first.parent / "previous-member"
        if first_dest.is_file():
            shutil.copyfile(first_dest, backup)
        first.replace(first_dest)
        try:
            second.replace(second_dest)
        except OSError:
            if backup.exists():
                backup.replace(first_dest)
            else:
                first_dest.unlink(missing_ok=True)
            raise
