"""Entrypoint checks that do not require a Git checkout or live accounts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def test_portable_bootstrap_uses_checkout_in_isolated_python(tmp_path):
    source = tmp_path / "source archive"
    source.mkdir()
    for filename in ("build_portable.py", "pyproject.toml", "LICENSE", "PORTABLE.md", "Build-Full-Silero.bat", "THIRD-PARTY-NOTICES.md"):
        shutil.copyfile(ROOT / filename, source / filename)
    shutil.copytree(
        ROOT / "src", source / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(ROOT / "scripts", source / "scripts")
    shutil.copytree(ROOT / "docs", source / "docs")
    # -I -S mimics what the build helper needs from a clean CPython:
    # no app installed, no PYTHONPATH, and no user site.
    runner = """
import runpy, sys
build = runpy.run_path(sys.argv[1])
assert 'lindoma' not in sys.modules
for step in ('create_directory_structure', 'bundle_source_code',
             'create_manifest', 'create_zip'):
    build[step]()
"""
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", runner, str(source / "build_portable.py")],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    dist = source / "dist"
    bundle = dist / "Lindoma-Portable"
    assert not (bundle / "config/settings.json").exists()
    assert (bundle / "models/manifest.json").is_file()
    assert (bundle / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert (bundle / "THIRD-PARTY-NOTICES.md").read_bytes() == (ROOT / "THIRD-PARTY-NOTICES.md").read_bytes()
    info = json.loads((bundle / "BUILD_INFO.json").read_text(encoding="utf-8"))
    assert info["commit"] is None
    assert len(info["source_sha256"]) == 64
    (archive,) = dist.glob("Lindoma-Portable-v*.zip")
    with zipfile.ZipFile(archive) as zip_file:
        names = set(zip_file.namelist())
        existing = tmp_path / "previous install" / "Lindoma-Portable" / "config/settings.json"
        existing.parent.mkdir(parents=True)
        previous = b'{"privacy":{"offline":true},"custom_field":"preserve me"}'
        existing.write_bytes(previous)
        zip_file.extractall(tmp_path / "previous install")
        assert existing.read_bytes() == previous
    assert {
        "Lindoma-Portable/LICENSE",
        "Lindoma-Portable/THIRD-PARTY-NOTICES.md",
        "Lindoma-Portable/Build-Full-Silero.bat",
        "Lindoma-Portable/Lindoma.ico",
        "Lindoma-Portable/docs/silero.md",
        "Lindoma-Portable/docs/silero-supply.md",
        "Lindoma-Portable/docs/gui-controls.md",
        "Lindoma-Portable/scripts/benchmark_silero.py",
        "Lindoma-Portable/src/lindoma/tts/assets/silero-runtime.json",
        "Lindoma-Portable/src/lindoma/voices/voice_index.json",
        "Lindoma-Portable/src/lindoma/voices/voice_index_schema.json",
        "Lindoma-Portable/src/lindoma/ui/static/mobile-panel.html",
    }.issubset(names)


def test_profile_path_does_not_depend_on_package_location(tmp_path):
    home = tmp_path / "empty profile"
    home.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HOME": str(home),
           "USERPROFILE": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    # Isolate application logic from machine-specific installed prerequisites.
    # Assert at the mkdir boundary so this regression also catches root/admin.
    runner = """
from pathlib import Path
from lindoma import cli
home = Path.home()
original = Path.mkdir
def mkdir(self, *args, **kwargs):
    if not self.is_relative_to(home):
        raise AssertionError(f'write attempted outside profile: {self}')
    return original(self, *args, **kwargs)
Path.mkdir = mkdir
def launch_gui(paths, user_paths):
    assert not paths.portable
    assert paths.config_file.is_relative_to(home)
    user_paths.ensure_dirs()
    return 0
cli.launch_gui = launch_gui
raise SystemExit(cli.main([]))
"""
    result = subprocess.run(
        [sys.executable, "-c", runner], cwd=tmp_path, env=env,
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert (home / ".config" / "lindoma").is_dir()


def test_setup_json_round_trips_without_utf8_stdout(tmp_path):
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONIOENCODING": "cp1252",
    }
    # Pass only ASCII command line text to subprocesses on every locale.
    runner = r"""
from lindoma.core.setup_twitch import gui_emit
gui_emit('polling', message='\u0416\u0434\u0443')
"""
    result = subprocess.run(
        [sys.executable, "-c", runner], cwd=tmp_path, env=env,
        capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.decode("utf-8")) == {"type": "polling", "message": "Жду"}
