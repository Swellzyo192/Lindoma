"""Side-by-side portable upgrade tests, with synthetic bundles and data only."""

from __future__ import annotations

import hashlib
import shutil
import socket
import stat
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from zipfile import BadZipFile, ZipFile, ZipInfo

import pytest

from lindoma.portable.upgrade import prepare_candidate
from lindoma.portable.upgrade_paths import check_name

if TYPE_CHECKING:
    from typing import BinaryIO, Never


class DiskUsage(NamedTuple):
    total: int
    used: int
    free: int


class Upgrade(NamedTuple):
    old: Path
    archive: Path
    destination: Path


# Launcher contents are inert text; tests must not execute anything.
_RELEASE = {
    "lindoma.bat": b"new",
    "Lindoma.exe": b"launcher",
    "BUILD_INFO.json": b'{"version": "0.5.4"}',
    "python/python.exe": b"python",
    "src/lindoma/__init__.py": b"new code",
    "vendor/site-packages/new-package.py": b"new package",
}
_USER_DATA = {
    "config/settings.json": (
        '{"default_volume": 0.01, "accent_dictionary": {"замок": "з+амок"}}'
    ).encode(),
    "cache/piper/custom-voice.onnx": b"model",
    "cache/piper/custom-voice.onnx.json": b"{}",
    "models/manifest.json": b'{"models": {}}',
}
_OLD_ONLY = {
    "lindoma.bat": b"old",
    "src/lindoma/__init__.py": b"old code",
    "vendor/site-packages/removed-package.py": b"removed package",
    "vendor/site-packages/removed-1.0.dist-info/METADATA": b"old package data",
    ".env": b"dummy legacy setting",
    "logs/session.log": b"dummy old log",
}


def _files(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def _write_zip(path: Path, members: dict[str, bytes], prefix: str = "") -> str:
    with ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(prefix + name, data)
    return _digest(path)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@pytest.fixture
def upgrade(tmp_path: Path) -> Upgrade:
    old = tmp_path / "old"
    for name, data in (_OLD_ONLY | _USER_DATA).items():
        path = old / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return Upgrade(old, tmp_path / "release.zip", tmp_path / "new")


@pytest.mark.parametrize("prefix", ["", "Lindoma-Portable/", "OtherRoot/"])
def test_candidate_contains_new_code_and_only_persistent_user_data(
    upgrade: Upgrade, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    def no_network(*_args: object, **_kwargs: object) -> Never:
        pytest.fail("The upgrade must not use the network")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    before = _files(upgrade.old)
    digest = _write_zip(upgrade.archive, _RELEASE, prefix)
    candidate = prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert candidate == upgrade.destination / "Lindoma-Portable"
    assert _files(candidate) == _RELEASE | _USER_DATA
    assert _files(upgrade.old) == before
    assert _digest(upgrade.archive) == digest


def test_bad_digest_is_rejected(upgrade: Upgrade) -> None:
    _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, "0" * 64, upgrade.destination)
    assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


@pytest.mark.parametrize(
    "member",
    [
        "../outside",
        "/absolute",
        "C:/absolute",
        "src/../../outside",
        "src/./evil",
        "src//double",
        "src/trailing.",
        "src/trailing ",
        "src/CON.txt",
        "src/aux/data",
        "src/file:stream",
        "src/LINDOMA/__init__.py",
        "config/settings.json",
        "Config/settings.json",
        "cache/file",
        "LOGS/file",
        ".ENV",
        "unwanted.log",
    ],
)
def test_unsafe_or_user_data_archive_entries_are_rejected(upgrade: Upgrade, member: str) -> None:
    digest = _write_zip(upgrade.archive, _RELEASE | {member: b"unsafe"})
    before = _files(upgrade.old)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


@pytest.mark.parametrize("member", [r"src\bad.py", "src/bad.py"])
def test_stored_path_separator_controls_portable_upgrade(upgrade: Upgrade, member: str) -> None:
    _write_zip(upgrade.archive, _RELEASE)
    with ZipFile(upgrade.archive, "a") as archive:
        # ZipInfo's constructor rewrites backslashes on Windows before writing.
        entry = ZipInfo("placeholder")
        entry.filename = member
        archive.writestr(entry, b"marker")
    with ZipFile(upgrade.archive) as archive:
        assert archive.infolist()[-1].orig_filename == member
    before = _files(upgrade.old)
    digest = _digest(upgrade.archive)
    if member == "src/bad.py":
        candidate = prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
        assert (candidate / member).read_bytes() == b"marker"
    else:
        with pytest.raises(ValueError, match=r"Invalid archive name|Unsupported Windows filename"):
            prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
        assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


@pytest.mark.parametrize(
    "name", ["CON", "con.txt", "aUx", "CoM1.dat", "LPT¹", "CONIN$", "conout$.txt"]
)
def test_reserved_device_names_are_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="Unsupported Windows filename"):
        check_name(name)


@pytest.mark.parametrize("name", ["config.json", "console.txt", "COM10", "note.aux"])
def test_ordinary_names_remain_supported(name: str) -> None:
    check_name(name)


@pytest.mark.parametrize("launcher", ["missing", "duplicated", "deep"])
def test_ambiguous_archive_root_is_rejected(upgrade: Upgrade, launcher: str) -> None:
    members = dict(_RELEASE)
    if launcher == "missing":
        del members["lindoma.bat"]
    elif launcher == "duplicated":
        members["another/lindoma.bat"] = b"duplicate"
    else:
        members = {"one/two/" + name: data for name, data in members.items()}
    digest = _write_zip(upgrade.archive, members)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert not upgrade.destination.exists()


def test_zip_symbolic_link_is_rejected(upgrade: Upgrade) -> None:
    _write_zip(upgrade.archive, _RELEASE)
    with ZipFile(upgrade.archive, "a") as archive:
        member = ZipInfo("src/link")
        member.create_system = 3
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(member, "../../outside")
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(
            upgrade.old, upgrade.archive, _digest(upgrade.archive), upgrade.destination
        )
    assert not upgrade.destination.exists()


@pytest.mark.parametrize("nonempty", [False, True])
def test_existing_destination_is_never_overwritten(upgrade: Upgrade, *, nonempty: bool) -> None:
    upgrade.destination.mkdir()
    if nonempty:
        (upgrade.destination / "keep.txt").write_bytes(b"unchanged")
    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.destination)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert _files(upgrade.destination) == before


def test_nested_destination_is_rejected(upgrade: Upgrade) -> None:
    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.old / "new")
    assert _files(upgrade.old) == before
    assert not (upgrade.old / "new").exists()


@pytest.mark.parametrize("failed_copy", [1, 2])
def test_copy_failure_leaves_original_and_no_destination(
    upgrade: Upgrade, monkeypatch: pytest.MonkeyPatch, failed_copy: int
) -> None:
    calls = 0
    original_copy = shutil.copyfileobj

    def fail_copy(src: BinaryIO, dst: BinaryIO, length: int = 0) -> None:
        nonlocal calls
        calls += 1
        if calls == failed_copy:
            message = "simulated copy failure"
            raise OSError(message)
        original_copy(src, dst, length)

    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)
    parent_before = set(upgrade.old.parent.iterdir())
    monkeypatch.setattr(shutil, "copyfileobj", fail_copy)
    with pytest.raises(OSError, match="simulated copy failure"):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert not upgrade.destination.exists()
    assert set(upgrade.old.parent.iterdir()) == parent_before
    assert _files(upgrade.old) == before


def _make_link(path: Path, target: Path, *, directory: bool = False) -> None:
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError:
        pytest.skip("Symbolic links unavailable")


def test_symlinked_existing_user_data_is_rejected(upgrade: Upgrade) -> None:
    outside = upgrade.old.parent / "outside"
    outside.write_bytes(b"outside")
    config = upgrade.old / "config/settings.json"
    config.unlink()
    _make_link(config, outside)
    digest = _write_zip(upgrade.archive, _RELEASE)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert outside.read_bytes() == b"outside"
    assert config.is_symlink()
    assert not upgrade.destination.exists()


def test_symlinked_parent_is_rejected(upgrade: Upgrade) -> None:
    parent = upgrade.old.parent
    link = parent / "parent-link"
    _make_link(link, parent, directory=True)
    digest = _write_zip(upgrade.archive, _RELEASE)
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(link / upgrade.old.name, upgrade.archive, digest, link / "new")
    assert not upgrade.destination.exists()


def test_corrupt_archive_with_expected_hash_leaves_no_destination(upgrade: Upgrade) -> None:
    upgrade.archive.write_bytes(b"not an archive")
    before = _files(upgrade.old)
    with pytest.raises((BadZipFile, ValueError, OSError)):
        prepare_candidate(
            upgrade.old, upgrade.archive, _digest(upgrade.archive), upgrade.destination
        )
    assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


def test_interrupt_leaves_no_destination(upgrade: Upgrade, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(*_args: object, **_kwargs: object) -> Never:
        raise KeyboardInterrupt

    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)
    monkeypatch.setattr(shutil, "copyfileobj", interrupt)
    with pytest.raises(KeyboardInterrupt):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


def test_duplicate_archive_member_is_rejected(upgrade: Upgrade) -> None:
    _write_zip(upgrade.archive, _RELEASE)
    with (
        ZipFile(upgrade.archive, "a") as archive,
        pytest.warns(UserWarning, match="Duplicate name"),
    ):
        archive.writestr("python/python.exe", b"other bytes")
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(
            upgrade.old, upgrade.archive, _digest(upgrade.archive), upgrade.destination
        )
    assert not upgrade.destination.exists()


def test_mixed_prefixed_archive_is_rejected(upgrade: Upgrade) -> None:
    _write_zip(upgrade.archive, _RELEASE, "Bundle/")
    with ZipFile(upgrade.archive, "a") as archive:
        archive.writestr("SecondRoot/stray.txt", b"unsafe")
    with pytest.raises((ValueError, OSError)):
        prepare_candidate(
            upgrade.old, upgrade.archive, _digest(upgrade.archive), upgrade.destination
        )
    assert not upgrade.destination.exists()


def test_low_disk_space_leaves_no_destination(
    upgrade: Upgrade, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)

    def full_disk(_path: object) -> DiskUsage:
        return DiskUsage(1, 1, 0)

    monkeypatch.setattr(shutil, "disk_usage", full_disk)
    with pytest.raises(OSError, match="Not enough free space"):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert not upgrade.destination.exists()
    assert _files(upgrade.old) == before


def test_destination_created_during_staging_is_not_overwritten(
    upgrade: Upgrade, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _write_zip(upgrade.archive, _RELEASE)
    before = _files(upgrade.old)
    original_mkdir = Path.mkdir

    def reserve(
        self: Path, mode: int = 0o777, *, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if self == upgrade.destination:
            original_mkdir(self)
            (self / "keep.txt").write_bytes(b"late arrival")
        original_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", reserve)
    with pytest.raises(FileExistsError):
        prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert _files(upgrade.destination) == {"keep.txt": b"late arrival"}
    assert _files(upgrade.old) == before


@pytest.mark.parametrize("local_manifest", [False, True])
def test_release_manifest_is_used_only_when_local_manifest_absent(
    upgrade: Upgrade, *, local_manifest: bool
) -> None:
    local = upgrade.old / "models/manifest.json"
    seed = b'{"models": {}, "last_check": null}'
    if not local_manifest:
        local.unlink()
    before = _files(upgrade.old)
    digest = _write_zip(upgrade.archive, _RELEASE | {"models/manifest.json": seed})
    candidate = prepare_candidate(upgrade.old, upgrade.archive, digest, upgrade.destination)
    assert (candidate / "models/manifest.json").read_bytes() == (
        _USER_DATA["models/manifest.json"] if local_manifest else seed
    )
    assert _files(upgrade.old) == before
