"""Регрессы детерминизма релизного пути (ШАГ R-ФИНИШ, п.4 и п.6)."""
import hashlib
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = (REPO / "build_portable.py").read_text(encoding="utf-8")


def test_release_path_uses_deterministic_packer():
    # Релизная сборка зовёт детермин-пакер, а НЕ shutil.make_archive.
    assert "pack_portable.pack(" in SRC
    assert "make_archive(" not in SRC


def test_bat_quotes_script_path():
    # Bat пробрасывает аргументы через %*; путь скрипта в кавычках —
    # пробелы в пути/аргументах не ломают строку вызова.
    assert r'\"%APP_DIR%scripts\\setup_twitch.py\" %*' in SRC


def test_pack_double_run_same_sha(tmp_path):
    import sys
    sys.path.insert(0, str(REPO / "scripts"))
    import pack_portable

    root = tmp_path / "bundle"
    (root / "a").mkdir(parents=True)
    (root / "a" / "f.txt").write_bytes(b"hello")
    (root / "b.bin").write_bytes(bytes(range(256)))
    z1 = tmp_path / "o1.zip"
    z2 = tmp_path / "o2.zip"
    pack_portable.pack(root, z1)
    pack_portable.pack(root, z2)
    h1 = hashlib.sha256(z1.read_bytes()).hexdigest()
    h2 = hashlib.sha256(z2.read_bytes()).hexdigest()
    assert h1 == h2