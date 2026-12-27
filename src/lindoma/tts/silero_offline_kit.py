"""Read the Windows v5.6 data kit without running anything from its directory.

All trusted identifiers/digests come from the installed application, never from
files in the kit. The optional marker only disables network fallback. Copied,
validated bytes in private staging are used for installation.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple, NotRequired, TypeAlias, TypedDict
from lindoma.core.model_transport import CancelCheck

if TYPE_CHECKING:
    from lindoma.user_paths import UserDataPaths

StageCallback: TypeAlias = Callable[[str, str], None]


class RuntimeArtifact(TypedDict):
    url: str
    sha256: str
    size: NotRequired[int]


class WheelArtifact(RuntimeArtifact):
    name: str
    platform: str


class RuntimeLock(TypedDict):
    schema_version: int
    python: RuntimeArtifact
    wheels: list[WheelArtifact]
    runtime_backend: NotRequired[str]

import hashlib
import os
from pathlib import Path
import stat


class OfflineKitError(ValueError):
    code = "offline_kit_invalid"


class OfflineKitPlatformError(OfflineKitError):
    code = "offline_kit_platform"


def _invalid() -> OfflineKitError:
    return OfflineKitError("Incomplete or invalid local Silero offline kit")


def _local_drive(path: Path) -> bool:
    if str(path).startswith(("//",chr(92)*2)):
        return False
    if os.name == "nt":
        import ctypes
        # Reject UNC, mapped network drives, unsupported or unidentified mounts.
        return ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) in (2,3,5,6)
    return True


def _safe_info(st: os.stat_result) -> bool:
    # Reject all reparse points (including junctions/cloud placeholders) and
    # offline/recall files. No retrieval of missing cloud content for this kit.
    return (not stat.S_ISLNK(st.st_mode)
            and not getattr(st,"st_file_attributes",0) & (0x400|0x1000|0x40000|0x400000))


def bundled_v56_kit(paths: UserDataPaths | None=None) -> Path | None:
    if paths is None:
        from lindoma.user_paths import current
        paths = current()
    if not paths.portable:
        return None
    root = Path(paths.root).absolute()
    folder = root / "models" / "silero-v56-offline"
    # If kit location is ambiguous/unsafe, enforce local validation rather than
    # switching to a network installation after the user chose a portable kit.
    if not _local_drive(root):
        return folder
    try:
        for directory in (*reversed(root.parents), root):
            if not _safe_info(directory.lstat()):
                return folder
        if os.path.lexists(root / "SILERO-V56-OFFLINE"):
            return folder
        model_dir = folder.parent
        if os.path.lexists(model_dir) and not _safe_info(model_dir.lstat()):
            return folder
        return folder if os.path.lexists(folder) else None
    except FileNotFoundError:
        return None
    except OSError:
        return folder


def _check_path(path: Path) -> None:
    if not _local_drive(path) or ".." in path.parts:
        raise _invalid()
    for parent in reversed(path.parents):
        st = parent.lstat()
        if not _safe_info(st) or not stat.S_ISDIR(st.st_mode):
            raise _invalid()
    info = path.lstat()
    if not _safe_info(info) or not stat.S_ISREG(info.st_mode):
        raise _invalid()


def copy_verified(source: Path | str, dest: Path | str, digest: str, size: int | None, limit: int, check: CancelCheck, report: Callable[[int, int], None] | None=None) -> None:
    """Hash the bytes actually copied; pinned byte count where published."""
    source = Path(source).absolute()
    check()
    try:
        _check_path(source)
        fd = os.open(source,os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0))
        with os.fdopen(fd,"rb") as reader:
            st = os.fstat(reader.fileno())
            if (not _safe_info(st) or not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= limit
                    or size is not None and size != st.st_size):
                raise _invalid()
            hasher = hashlib.sha256()
            count = 0
            with Path(dest).open("xb") as writer:
                while chunk := reader.read(1024*1024):
                    check()
                    count += len(chunk)
                    if count > st.st_size:
                        raise _invalid()
                    hasher.update(chunk)
                    writer.write(chunk)
                    if report is not None:
                        report(count, st.st_size)
            if count != st.st_size or hasher.hexdigest() != digest:
                raise _invalid()
    except InterruptedError:
        raise
    except OSError:
        raise _invalid() from None
    check()


class KitInput(NamedTuple):
    relative: Path
    artifact: RuntimeArtifact
    limit: int


def runtime_inputs(lock: RuntimeLock, target: str) -> list[KitInput]:
    inputs: list[KitInput] = []
    if target == "windows":
        inputs.append(KitInput(Path("python.tar.gz"), lock["python"], 60 * 1024**2))
    elif target != "linux":
        raise OfflineKitPlatformError("Unsupported offline kit platform")
    for wheel in lock["wheels"]:
        if wheel["platform"] not in (target, "any"):
            continue
        name = wheel["name"]
        if Path(name).name != name or not name.endswith(".whl") or "/" in name or chr(92) in name:
            raise _invalid()
        inputs.append(KitInput(Path("wheels") / name, wheel, 500 * 1024**2))
    return inputs


def check_directory(path: Path) -> None:
    if not _local_drive(path) or ".." in path.parts:
        raise _invalid()
    try:
        for directory in (*reversed(path.parents), path):
            info = directory.lstat()
            if not _safe_info(info) or not stat.S_ISDIR(info.st_mode):
                raise _invalid()
    except OSError:
        raise _invalid() from None


def stage_kit(kit: Path | str, tmp: Path | str, model_stage: Path, lock: RuntimeLock, *, model_name: str, model_digest: str, model_size: int | None,
              model_limit: int, check: CancelCheck, component: StageCallback, target: str = "windows",
              allow_flat: bool = False) -> dict[str, Path]:
    """Verify every required input before creating the runtime or executing pip."""
    kit = Path(kit).absolute()
    check_directory(kit)
    flat = allow_flat and not os.path.lexists(kit / "wheels")
    private = Path(tmp) / "offline-inputs"
    private.mkdir(mode=0o700)
    component("verify", model_name)
    copy_verified(kit / model_name, model_stage, model_digest, model_size, model_limit, check)
    result: dict[str, Path] = {}
    for item in runtime_inputs(lock, target):
        path = item.relative
        source = kit / (path.name if flat else path)
        destination = private / path.name
        component("verify", "CPython" if path.name == "python.tar.gz" else path.name.split("-")[0])
        copy_verified(source, destination, item.artifact["sha256"], item.artifact.get("size"), item.limit, check)
        result[item.artifact["url"]] = destination
    return result
