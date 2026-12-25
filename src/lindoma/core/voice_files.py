"""Installation of pinned voice files into the cache of an engine."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from lindoma.core.logger import get_logger
from lindoma.core.model_transport import MIB, checked_cache_path, matches_digest, stream_artifact

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lindoma.core.voice_downloader import ProgressCallback
    from lindoma.core.voice_pins import PinnedFile


def file_path(directory: Path, file: PinnedFile) -> Path:
    return checked_cache_path(directory, file.url.rsplit("/", 1)[1])


def all_match(
    directory: Path, files: Sequence[PinnedFile], check: Callable[[Path, int, str], bool]
) -> bool:
    """Apply ``looks_installed`` or ``matches_digest`` to every file."""
    try:
        return all(check(file_path(directory, file), file.size, file.sha256) for file in files)
    except (OSError, ValueError):
        return False


def install_files(
    directory: Path,
    files: Sequence[PinnedFile],
    origins: frozenset[str],
    on_progress: ProgressCallback | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> None:
    """Download the missing and the damaged files; publish them when all have arrived."""
    missing = [file for file in files if not all_match(directory, [file], matches_digest)]
    if not missing:
        return
    label = file_path(directory, files[0]).name
    log = get_logger("voice_files")
    log.voice_download_started(voice_id=label)
    started = time.perf_counter()
    total = sum(file.size for file in missing) / MIB
    written = 0

    def progress(_percent: float, mib: float, _total: float) -> None:
        if on_progress is not None:
            done = written / MIB + mib
            on_progress(100 * done / total, done, total)

    directory.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=".voice-download-", dir=directory) as work:
            for file in missing:
                written += stream_artifact(
                    file.url,
                    file_path(Path(work), file),
                    origins=origins,
                    expected_size=file.size,
                    expected_sha256=file.sha256,
                    on_progress=progress,
                    check_cancelled=check_cancelled,
                )
            if check_cancelled is not None:
                check_cancelled()
            for file in missing:
                file_path(Path(work), file).replace(file_path(directory, file))
    except Exception as exc:
        log.voice_download_failed(
            voice_id=label, error_type=type(exc).__name__, bytes_written=written
        )
        raise
    log.voice_download_completed(
        voice_id=label,
        bytes_written=written,
        duration_ms=(time.perf_counter() - started) * 1000,
    )
