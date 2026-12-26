"""Low-trio: .env is read as utf-8-sig — BOM does not corrupt the first line."""

import os
import pytest

from lindoma.core.env import load_env_file


def test_load_env_file_reads_utf8_sig_bom(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_bytes("\ufeffLINDOMA_BOM_KEY=1\n".encode("utf-8"))
    monkeypatch.delenv("LINDOMA_BOM_KEY", raising=False)
    load_env_file(tmp_path / ".env")
    assert os.environ.get("LINDOMA_BOM_KEY") == "1"


@pytest.mark.skipif(os.name == "nt", reason="Windows uses Credential Manager")
def test_read_keeps_open_profile_snapshot_during_atomic_renewal(tmp_path, monkeypatch):
    from lindoma.core.env import read_private_env_text

    profile, replacement = tmp_path / 'profile', tmp_path / 'renewed'
    profile.write_bytes(b'OLD=1\r\n')
    replacement.write_bytes(b'NEW=1\r\n')
    original_open = os.open

    def open_then_renew(path, flags):
        fd = original_open(path, flags)
        if replacement.exists():
            replacement.replace(profile)
        return fd

    with monkeypatch.context() as context:
        context.setattr(os, 'open', open_then_renew)
        assert read_private_env_text(profile, preserve_format=True) == 'OLD=1\r\n'
    assert read_private_env_text(profile) == 'NEW=1\n'


@pytest.mark.skipif(os.name == 'nt', reason='Windows uses Credential Manager')
@pytest.mark.parametrize('bad_metadata', ['owner', 'multiple-links', 'nonregular'])
def test_renewal_does_not_weaken_descriptor_checks(tmp_path, monkeypatch, bad_metadata):
    import stat
    from types import SimpleNamespace
    from lindoma.core.env import read_private_env_text

    profile = tmp_path / 'fixture'
    profile.write_text('MARKER=1', encoding='utf-8')
    metadata = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=os.getuid(), st_nlink=0)
    if bad_metadata == 'owner':
        metadata.st_uid += 1
    elif bad_metadata == 'multiple-links':
        metadata.st_nlink = 2
    else:
        metadata.st_mode = stat.S_IFDIR | 0o700
    with monkeypatch.context() as context:
        context.setattr(os, 'fstat', lambda fd: metadata)
        with pytest.raises(OSError, match='Unsafe Twitch settings file'):
            read_private_env_text(profile)
