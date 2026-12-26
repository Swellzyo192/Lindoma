"""Legacy metadata-only loader. Disk entry points never execute.

Actual approved audio processors use lindoma.plugins.audio. This compatibility
class can inspect explicit directories and return inert Plugin metadata, not
install or execute third-party Python.
"""

from __future__ import annotations

import json
import re
import stat
from itertools import islice
from pathlib import Path

from lindoma.plugins.base import Plugin, PluginMetadata, PluginState


class PluginLoader:
    BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"  # historical only
    _MAX_MANIFEST = 64 * 1024
    _MAX_ENTRIES = 256

    def __init__(self, search_dirs: list[Path | str] | None = None):
        self.search_dirs = [Path(d) for d in (search_dirs or [])]
        self._plugins: dict[str, Plugin] = {}

    @staticmethod
    def _no_link(path):
        return not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()

    def discover(self) -> dict[str, PluginMetadata]:
        """Only explicit bounded metadata discovery, never import."""
        found: dict[str, PluginMetadata] = {}
        for search_dir in self.search_dirs[:16]:
            if not self._no_link(search_dir) or not search_dir.is_dir():
                continue
            try:
                entries = sorted(
                    islice(search_dir.iterdir(), self._MAX_ENTRIES), key=lambda p: p.name
                )
            except OSError:
                continue
            for entry in entries:
                if not self._no_link(entry) or not entry.is_dir():
                    continue
                try:
                    manifest = entry / "plugin.json"
                    if not manifest.exists():
                        manifest = entry / "manifest.json"
                    if not self._no_link(manifest):
                        continue
                    if manifest.exists():
                        st = manifest.stat()
                        if not stat.S_ISREG(st.st_mode) or st.st_size > self._MAX_MANIFEST:
                            continue
                        with manifest.open("rb") as stream:
                            raw = stream.read(self._MAX_MANIFEST + 1)
                        if len(raw) > self._MAX_MANIFEST:
                            continue
                        data = json.loads(raw)
                        if not isinstance(data, dict):
                            continue
                    else:
                        data = {}
                    fields = {
                        k: data.get(k, default)
                        for k, default in (
                            ("id", entry.name),
                            ("name", entry.name),
                            ("version", "0.1.0"),
                            ("description", ""),
                            ("author", ""),
                            ("entry_point", ""),
                        )
                    }
                    if not all(type(v) is str and len(v) <= 4096 for v in fields.values()):
                        continue
                    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}", fields["id"]):
                        continue
                    meta = PluginMetadata(**fields)
                    if len(found) >= self._MAX_ENTRIES:
                        return found
                    found.setdefault(meta.id, meta)
                except (OSError, ValueError, TypeError):
                    continue
        return found

    def load(self, plugin_id: str, metadata: PluginMetadata | None = None) -> Plugin:
        meta = metadata or self._find_metadata(plugin_id)
        if not meta or type(meta) is not PluginMetadata or meta.id != plugin_id:
            raise FileNotFoundError("Plugin metadata not found")
        if meta.entry_point:
            raise ValueError("External plugin entry points are unsupported")
        if plugin_id in self._plugins:
            return self._plugins[plugin_id]
        plugin = self._instantiate(meta)
        plugin.state = PluginState.LOADED
        self._plugins[plugin_id] = plugin
        return plugin

    def _find_metadata(self, plugin_id: str) -> PluginMetadata | None:
        return self.discover().get(plugin_id)

    def _instantiate(self, metadata: PluginMetadata) -> Plugin:
        if metadata.entry_point:
            raise ValueError("External plugin entry points are unsupported")
        return Plugin(metadata)

    def load_all(self) -> dict[str, Plugin]:
        return {
            plugin_id: self.load(plugin_id, meta)
            for plugin_id, meta in self.discover().items()
            if not meta.entry_point
        }

    @property
    def plugins(self) -> dict[str, Plugin]:
        return dict(self._plugins)

    def clear(self) -> None:
        self._plugins.clear()
