"""Small bounded HTTPS transport and cache helpers for trusted model assets."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import BinaryIO, ContextManager, IO, Protocol, TypeAlias, cast
from urllib.request import Request
from typing_extensions import override


CancelCheck: TypeAlias = Callable[[], None]
ProgressCallback: TypeAlias = Callable[[float, float, float], None]


class TransferResponse(Protocol):
    """Minimal readable response; test streams need not have HTTP headers."""

    def read(self, size: int = -1, /) -> bytes: ...


UrlOpener: TypeAlias = Callable[[str], AbstractContextManager[TransferResponse]]

import hashlib
import errno
import http.client
import os
import socket
import ssl
import re
import shutil
import stat
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

MAX_MODEL_BYTES = 500 * 1024 * 1024
READ_TIMEOUT = 15
FILE_DEADLINE = 180
_CATALOG_MIN_BYTES_PER_SECOND = 128 * 1024
_CATALOG_MAX_SECONDS = 3600
_CATALOG_RETRY_DELAYS = (1.0, 3.0)
CHUNK_SIZE = 64 * 1024
_PUBLISH_LOCK = threading.RLock()
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{device}{i}" for device in ("COM", "LPT") for i in range(1, 10)
}

PIPER_ORIGINS = frozenset({
    "huggingface.co",
    "cdn-lfs.huggingface.co",
    "cdn-lfs.hf.co",
    "cdn-lfs-us-1.hf.co",
    "cdn-lfs-eu-1.hf.co",
    "cas-bridge.xethub.hf.co",
    "us.aws.cdn.hf.co",
    "eu.aws.cdn.hf.co",
})
KOKORO_ORIGINS = frozenset({
    "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
})


class DownloadError(RuntimeError):
    """The upstream transfer or artifact did not pass validation."""


    def __init__(self, message: str, *, code: str="download", host: str="", retryable: bool=False, retry_after: float=0) -> None:
        super().__init__(message)
        self.code = code
        self.host = host
        self.attempts = 1
        self.retryable = retryable
        self.retry_after = retry_after


def _network_error(exc: BaseException, host: str) -> DownloadError:
    """Classify transport exceptions without showing URLs, addresses, proxy credentials or OS text."""
    reason = exc.reason if isinstance(exc, URLError) else exc
    transient = False
    if isinstance(reason, ssl.SSLCertVerificationError):
        code, message = "tls_certificate", "Model host TLS certificate could not be verified"
    elif isinstance(reason, ssl.SSLError):
        code, message = "tls", "Secure connection to the model host failed"
    elif isinstance(reason, socket.gaierror):
        code, message = "dns", "Could not resolve the model host or configured proxy"
        transient = reason.errno in {getattr(socket,"EAI_AGAIN",-3),11002}
    elif isinstance(reason, TimeoutError) or getattr(reason,"errno",None) in {errno.ETIMEDOUT,10060}:
        code, message, transient = "timeout", "Connection to the model host timed out", True
    elif isinstance(reason,ConnectionRefusedError) or getattr(reason,"errno",None) in {errno.ECONNREFUSED,10061}:
        code, message, transient = "connection_refused", "Connection to the model host or configured proxy refused", True
    elif isinstance(reason,(http.client.IncompleteRead, http.client.RemoteDisconnected, ConnectionError)) or getattr(reason,"errno",None) in {errno.ECONNRESET,errno.ECONNABORTED,10053,10054}:
        code, message, transient = "connection_reset", "Connection to the model host was interrupted", True
    elif isinstance(reason,OSError) and str(reason).startswith("Tunnel connection failed: 407 "):
        # HTTPS CONNECT failures can arrive as URLError(OSError(...)), not HTTPError.
        code, message = "proxy_auth", "Configured proxy requires authentication"
    else:
        code, message = "network", "Could not connect to the model host"
    return DownloadError(message,code=code,host=host,retryable=transient)


def checked_cache_path(cache_dir: Path, filename: str) -> Path:
    """Reject an unsafe filename or cache leaf; the caller owns the cache root.

    Ancestors may contain OS profile redirects, but the selected cache directory
    and its model files must not themselves be symlinks. Check existing files
    with lstat so a dangling link is rejected as well.
    """
    if not _SEGMENT.fullmatch(filename) or filename.split(".")[0].upper() in _WINDOWS_RESERVED:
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
        # Do not log full redirect URLs; signed CDNs may embed credentials.
        raise DownloadError("Unexpected model download origin", code="origin")


class TrustedModelRedirect(HTTPRedirectHandler):
    """Check all redirect hops before urllib follows them."""

    max_redirections = 4
    max_repeats = 2

    def __init__(self, origins: frozenset[str]) -> None:
        self.origins = origins
        self.last_host = ""

    @override
    def redirect_request(self, req: Request, fp: IO[bytes], code: int, msg: str, headers: http.client.HTTPMessage, newurl: str) -> Request | None:
        ensure_https_origin(newurl, self.origins)
        self.last_host = cast(str, urlsplit(newurl).hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_trusted(url: str, origins: frozenset[str]) -> ContextManager[TransferResponse]:
    """Open HTTPS with timeout, trusted redirects, and default cert verification."""
    ensure_https_origin(url,origins)
    redirects = TrustedModelRedirect(origins)
    initial = cast(str, urlsplit(url).hostname)
    try:
        # Keep urllib's existing OS/environment proxy and default verified HTTPS
        # context. No alternate proxy, forced direct retry or bundled CA override.
        return cast(AbstractContextManager[TransferResponse], build_opener(redirects).open(url, timeout=READ_TIMEOUT))
    except HTTPError as exc:
        try:
            status = exc.code
            if type(status) is not int or not 100 <= status <= 599:
                raise DownloadError("Invalid response from model host",code="network",host=redirects.last_host or initial) from None
            raw = exc.headers.get("Retry-After") if exc.headers else None
            retryable = status in (408,429,500,502,503,504)
            delay = 0
            if raw is not None:
                # Do not retry early when the server asks for a long/date delay.
                if re.fullmatch(r"[0-5]",str(raw).strip()):
                    delay = int(raw)
                else:
                    retryable = False
            raise DownloadError(f"Model host returned HTTP {status}",
                                code="proxy_auth" if status==407 else f"http_{status}",
                                host=redirects.last_host or initial,retryable=retryable,retry_after=delay) from None
        finally:
            exc.close()
    except (OSError,http.client.HTTPException) as exc:
        raise _network_error(exc,redirects.last_host or initial) from None


def _pause_for_retry(seconds: float, deadline: float, check: CancelCheck | None) -> None:
    until = time.monotonic() + seconds
    while True:
        if check:
            check()
        now = time.monotonic()
        if now >= deadline:
            raise DownloadError("Model download deadline exceeded",code="deadline")
        if now >= until:
            return
        time.sleep(min(.05,until-now,deadline-now))


def _is_catalog_asset(url: str, origins: frozenset[str], size: int | None, digest: str | None) -> bool:
    """Match only exact built-in catalog pins, never user-supplied repositories."""
    if type(size) is not int or size <= 0 or not digest:
        return False
    if origins == PIPER_ORIGINS:
        from lindoma.core.piper_assets import is_catalog_asset
        if is_catalog_asset(url, size, digest):
            return True
        if url.startswith("https://huggingface.co/zaakirio/kokoro-ru/resolve/"):
            from lindoma.tts import kokoro_ru
            return kokoro_ru.is_catalog_asset(url, size, digest)
    elif origins == KOKORO_ORIGINS and url.startswith(
            "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"):
        from lindoma.tts import kokoro_engine as stock
        return (url, size, digest) in (
            (stock.MODEL_URL, stock.MODEL_BYTES, stock.MODEL_SHA256),
            (stock.VOICES_URL, stock.VOICES_BYTES, stock.VOICES_SHA256))
    return False


def stream_artifact(
    url: str,
    destination: Path,
    *,
    origins: frozenset[str],
    max_bytes: int = MAX_MODEL_BYTES,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    on_progress: ProgressCallback | None=None,
    url_opener: UrlOpener | None=None,
    check_cancelled: CancelCheck | None=None,
    pinned_runtime_transfer: bool=False,
) -> int:
    """Check length/deadline/digest before a private staged file may be published."""
    from lindoma.core.privacy import require_network
    require_network()
    ensure_https_origin(url, origins)
    # Explicit exception for the built-in, digest-pinned Silero installer only.
    # A slow but progressing large transfer can exceed three minutes; socket
    # inactivity still times out after READ_TIMEOUT, and the total is bounded.
    runtime_origins = {"models.silero.ai", "download-r2.pytorch.org", "download.pytorch.org",
                       "files.pythonhosted.org", "github.com", "release-assets.githubusercontent.com",
                       "objects.githubusercontent.com"}
    if pinned_runtime_transfer and (not re.fullmatch(r"[a-f0-9]{64}", expected_sha256 or "")
                                    or not origins or not origins.issubset(runtime_origins)):
        raise ValueError("Extended deadline requires a pinned runtime component")
    large_cuda = False
    if pinned_runtime_transfer and max_bytes > MAX_MODEL_BYTES:
        from lindoma.tts.silero_cuda_assets import CUDA_URL, CUDA_SIZE, CUDA_SHA256, CUDA_ORIGINS
        large_cuda = (url == CUDA_URL and expected_size == max_bytes == CUDA_SIZE
                      and expected_sha256 == CUDA_SHA256 and bool(origins) and origins <= CUDA_ORIGINS)
        if not large_cuda:
            raise ValueError("Large runtime transfers require the exact pinned CUDA artifact")
    # All attempts for a file share one wall-clock budget. Socket read
    # timeouts, staging limits and content validation are independent of it.
    seconds: float = FILE_DEADLINE
    pinned = bool(re.fullmatch(r"[a-f0-9]{64}", expected_sha256 or ""))
    retry_delays = (0.5,) if pinned else ()
    if pinned_runtime_transfer:
        seconds = max(FILE_DEADLINE, min(14400 if large_cuda else 3600,
                                         (expected_size or max_bytes) / (48 * 1024) + 60))
    elif pinned and expected_size is not None and _is_catalog_asset(
            url, origins, expected_size, expected_sha256):
        seconds = min(_CATALOG_MAX_SECONDS,
                      FILE_DEADLINE + expected_size / _CATALOG_MIN_BYTES_PER_SECOND)
        retry_delays = _CATALOG_RETRY_DELAYS
    deadline = time.monotonic() + seconds
    # A retry starts at byte zero in the same exclusively opened staging file.
    from contextlib import ExitStack
    host = cast(str, urlsplit(url).hostname)
    with ExitStack() as stack:
        handle: BinaryIO | None = None
        complete = False
        def cleanup(identity: os.stat_result) -> None:
            if complete:
                return
            try:
                if os.path.samestat(destination.lstat(),identity):
                    destination.unlink()
            except FileNotFoundError:
                pass
        for attempt in range(1, len(retry_delays) + 2):
            if check_cancelled:
                check_cancelled()
            try:
                if attempt > 1:
                    require_network()
                opened = url_opener(url) if url_opener is not None else open_trusted(url, origins)
                with opened as response:
                    response_url: object = getattr(response, "geturl")() if hasattr(response,"geturl") else None
                    if isinstance(response_url,str):
                        ensure_https_origin(response_url,origins)
                        host = cast(str, urlsplit(response_url).hostname)
                    if handle is None:
                        handle = destination.open("xb")
                        stack.callback(cleanup,os.fstat(handle.fileno()))
                        stack.callback(handle.close)  # close before unlink, including on Windows
                    else:
                        handle.seek(0)
                        handle.truncate()
                    count = _receive(response, handle, host, deadline, expected_size, expected_sha256,
                                     max_bytes, check_cancelled, on_progress)
                    handle.flush()
                if check_cancelled:
                    check_cancelled()
                complete = True
                return count
            except DownloadError as error:
                error.attempts = attempt
                if not error.host:
                    error.host = host
                if attempt > len(retry_delays) or not error.retryable:
                    raise
                try:
                    _pause_for_retry(max(retry_delays[attempt - 1], error.retry_after),
                                     deadline, check_cancelled)
                except DownloadError as pause_error:
                    pause_error.host = error.host
                    pause_error.attempts = attempt
                    raise
        raise AssertionError("transfer attempt range is empty")


def _receive(response: TransferResponse, handle: BinaryIO, host: str, deadline: float, expected_size: int | None, expected_sha256: str | None,
             max_bytes: int, check_cancelled: CancelCheck | None, on_progress: ProgressCallback | None) -> int:
    digest = hashlib.sha256() if expected_sha256 is not None else None
    written = 0
    headers = cast(Mapping[str, str], getattr(response, "headers", {}))
    raw_length = headers.get("Content-Length")
    declared: int | None = None
    if raw_length is not None:
        try:
            declared = int(raw_length)
        except (TypeError, ValueError):
            raise DownloadError("Invalid model download length",code="size") from None
        if (not 0 < declared <= max_bytes
                or expected_size is not None and declared != expected_size):
            raise DownloadError("Unexpected model download length",code="size")
    total = expected_size or declared
    # HTTPResponse.read1 returns after an underlying read instead of
    # waiting indefinitely for a whole chunk from a slow trickle.
    read = cast(Callable[[int], bytes], getattr(response, "read1", None) or response.read)
    while True:
        if time.monotonic() >= deadline:
            raise DownloadError("Model download deadline exceeded",code="deadline")
        if check_cancelled is not None:
            check_cancelled()
        try:
            chunk = read(CHUNK_SIZE)
        except (OSError,http.client.HTTPException) as exc:
            raise _network_error(exc,host) from None
        if check_cancelled is not None:
            check_cancelled()
        if time.monotonic() >= deadline:
            raise DownloadError("Model download deadline exceeded",code="deadline")
        if not chunk:
            break
        written += len(chunk)
        if written > max_bytes or total and written > total:
            raise DownloadError("Model download exceeds its expected length",code="size")
        if digest is not None:
            digest.update(chunk)
        handle.write(chunk)
        if on_progress is not None:
            mb = 1024 * 1024
            on_progress(100 * written / total if total else 0, written / mb,
                        total / mb if total else 0)
    if not written or total and written != total:
        raise DownloadError("Incomplete model download",code="truncated",retryable=True)
    if digest is not None and digest.hexdigest() != expected_sha256:
        raise DownloadError("Model checksum does not match the pinned upstream asset",code="integrity")
    return written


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
