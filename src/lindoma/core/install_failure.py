"""Finite installation diagnostic vocabulary. Never surface external exception text."""

import errno

CODES = frozenset(
    {
        "dns",
        "timeout",
        "tls_certificate",
        "tls",
        "connection_refused",
        "connection_reset",
        "network",
        "proxy_auth",
        "truncated",
        "deadline",
        "integrity",
        "origin",
        "size",
        "offline_kit_invalid",
        "offline_kit_platform",
        "offline",
        "permission",
        "disk_full",
        "cancelled",
        "invalid_local",
        "unexpected",
        *(f"http_{n}" for n in range(400, 600)),
    }
)
STAGES = frozenset({"verify", "model", "probe", "publish", "runtime", "unpack", "install", "wheel"})
# Only fixed publisher hostnames, never strings supplied by an added community source.
HOSTS = frozenset(
    {
        "models.silero.ai",
        "www.python.org",
        "python.org",
        "download.pytorch.org",
        "download-r2.pytorch.org",
        "files.pythonhosted.org",
        "huggingface.co",
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)


def failure_code(exc):
    code = getattr(exc, "code", None)
    if type(code) is str and code in CODES:
        return code
    if isinstance(exc, InterruptedError):
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, PermissionError):
        return (
            "offline" if str(exc).startswith("Offline mode / Автономный режим:") else "permission"
        )
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "disk_full"
    return "unexpected"
