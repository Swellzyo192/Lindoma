"""Windows Twitch storage through Credential Manager's native generic credentials."""
from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import TypeAlias, cast
from urllib.parse import parse_qsl, urlsplit

CLIENT_KEY = "LINDOMA_TWITCH_CLIENT_ID"
ACCESS_KEY = "LINDOMA_TWITCH_TOKEN"
REFRESH_KEY = "LINDOMA_TWITCH_REFRESH_TOKEN"
EXPIRES_KEY = "LINDOMA_TWITCH_EXPIRES_AT"
LOGIN_KEY = "LINDOMA_TWITCH_LOGIN"
STORED_KEYS = (CLIENT_KEY, ACCESS_KEY, REFRESH_KEY, EXPIRES_KEY, LOGIN_KEY)


def safe_login(value: object) -> str:
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,25}", value) else ""
_ERROR_NOT_FOUND = 1168
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_MAX_CREDENTIAL_BLOB = 2560


class CredentialStoreError(OSError):
    """Credential Manager failed; do not fall back to a plaintext file."""


def using_windows() -> bool:
    return os.name == "nt"


def is_twitch_activation_url(url: str) -> bool:
    """Accept only the documented Twitch HTTPS browser activation route."""
    if (not url or len(url) > 1024 or "\\" in url
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)):
        return False
    try:
        parts = urlsplit(url)
        query = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=4)
        return (
            parts.scheme == "https"
            and parts.hostname in {"www.twitch.tv", "twitch.tv", "id.twitch.tv"}
            and parts.username is None and parts.password is None
            and parts.port in (None, 443) and parts.path == "/activate"
            and not parts.fragment and len({key for key, _ in query}) == len(query)
            and all(
                (key == "public" and value in {"true", "false"})
                or (key == "device-code" and is_twitch_user_code(value))
                for key, value in query
            )
        )
    except ValueError:
        return False


def is_twitch_user_code(code: str) -> bool:
    return bool(code) and len(code) <= 40 and all(
        c.isascii() and (c.isalnum() or c == "-") for c in code
    )


def _check_values(values: object) -> dict[str, str]:
    if not isinstance(values, dict):
        raise CredentialStoreError("Invalid Twitch credential record")
    selected = {k: values[k] for k in STORED_KEYS if k in values}
    if not all(
        isinstance(value, str) and value
        and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
        for value in selected.values()
    ) or not all(k in selected for k in (CLIENT_KEY, ACCESS_KEY)):
        raise CredentialStoreError("Invalid Twitch credential record")
    if LOGIN_KEY in selected and not safe_login(selected[LOGIN_KEY]):
        raise CredentialStoreError("Invalid Twitch account metadata")
    if EXPIRES_KEY in selected:
        try:
            expires = float(selected[EXPIRES_KEY])
        except ValueError:
            raise CredentialStoreError("Invalid Twitch credential record") from None
        if not math.isfinite(expires) or expires <= 0:
            raise CredentialStoreError("Invalid Twitch credential record")
    # Every selected value passed the string/nonempty checks above.
    return cast(dict[str, str], selected)


def _profile_target(profile: Path) -> str:
    # Stable identity only, not password processing. Different portable roots
    # are isolated and cannot carry credentials by copying a folder.
    identity = os.path.normcase(str(profile.parent.resolve() / profile.name))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return f"Lindoma/Twitch/v1/{digest}"


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


# Buffer parameters are opaque ctypes pointer/byref objects; callers construct
# the exact native structure above. The native argtypes/restype stay authoritative.
_CredRead: TypeAlias = Callable[[str, int, int, object], int]
_CredWrite: TypeAlias = Callable[[object, int], int]
_CredFree: TypeAlias = Callable[[object], None]


def _native_functions() -> tuple[_CredRead, _CredWrite, _CredFree]:
    try:
        api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        read, write, free = api.CredReadW, api.CredWriteW, api.CredFree
        read.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_Credential)),
        ]
        read.restype = wintypes.BOOL
        write.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        write.restype = wintypes.BOOL
        free.argtypes = [ctypes.c_void_p]
        free.restype = None
    except (AttributeError, OSError):
        raise CredentialStoreError("Windows Credential Manager unavailable") from None
    return cast(_CredRead, read), cast(_CredWrite, write), cast(_CredFree, free)


def read_windows(profile: Path) -> dict[str, str]:
    read, _, free = _native_functions()
    buffer = ctypes.POINTER(_Credential)()
    if not read(_profile_target(profile), _CRED_TYPE_GENERIC, 0, ctypes.byref(buffer)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return {}
        raise CredentialStoreError("Windows Credential Manager unavailable")
    try:
        record = buffer.contents
        if not 0 < record.CredentialBlobSize <= _MAX_CREDENTIAL_BLOB or not record.CredentialBlob:
            raise CredentialStoreError("Invalid Twitch credential record")
        payload = ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize)
        return _check_values(json.loads(payload.decode("utf-8")))
    except (ValueError, UnicodeError):
        raise CredentialStoreError("Invalid Twitch credential record") from None
    finally:
        free(buffer)


def write_windows(profile: Path, values: dict[str, str]) -> None:
    _, write, _ = _native_functions()
    payload = json.dumps(_check_values(values), separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(payload) > _MAX_CREDENTIAL_BLOB:
        raise CredentialStoreError("Twitch credential record too long for Credential Manager")
    buffer = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    try:
        credential = _Credential(
            Type=_CRED_TYPE_GENERIC,
            TargetName=_profile_target(profile),
            CredentialBlobSize=len(payload),
            CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)),
            Persist=_CRED_PERSIST_LOCAL_MACHINE,
            UserName="Lindoma Twitch",
        )
        if not write(ctypes.byref(credential), 0):
            raise CredentialStoreError("Windows Credential Manager unavailable")
    finally:
        ctypes.memset(buffer, 0, len(buffer))


def delete_windows(profile: Path) -> None:
    """Forget only the native generic record for this exact Lindoma profile."""
    try:
        api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        delete = api.CredDeleteW
        delete.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        delete.restype = wintypes.BOOL
        if not delete(_profile_target(profile), _CRED_TYPE_GENERIC, 0):
            if ctypes.get_last_error() != _ERROR_NOT_FOUND:
                raise CredentialStoreError("Windows Credential Manager unavailable")
    except (AttributeError, OSError):
        raise CredentialStoreError("Windows Credential Manager unavailable") from None
