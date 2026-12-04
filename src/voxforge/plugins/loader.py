"""Plugin loader — discovers and imports plugins from disk."""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from voxforge.plugins.base import Plugin, PluginMetadata, PluginState
from voxforge.plugins.hooks import HookType


class PluginLoader:
    """Discovers and loads plugins from a directory."""

    BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"

    def __init__(self, search_dirs: list[Path | str] | None = None):
        self.search_dirs = [
            Path(d) for d in (search_dirs or [self.BUILTIN_DIR])
        ]
        self._plugins: dict[str, Plugin] = {}

    def discover(self) -> dict[str, PluginMetadata]:
        """Scan all search dirs for plugins. Returns metadata dict."""
        found: dict[str, PluginMetadata] = {}
        for search_dir in self.search_dirs:
            if not search_dir.exists():
                continue
            for entry in sorted(search_dir.iterdir()):
                if not entry.is_dir():
                    continue
                manifest = entry / "plugin.json"
                if not manifest.exists():
                    manifest = entry / "manifest.json"
                if not manifest.exists():
                    # Try by convention: directory name = plugin name
                    found[entry.name] = PluginMetadata(
                        id=entry.name,
                        name=entry.name,
                        version="0.1.0",
                        description=f"Discovered plugin from {entry.name}",
                        entry_point=f"voxforge.plugins.{entry.name}",
                    )
                    continue
                try:
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                    meta = PluginMetadata(
                        id=data.get("id", entry.name),
                        name=data.get("name", entry.name),
                        version=data.get("version", "0.1.0"),
                        description=data.get("description", ""),
                        author=data.get("author", ""),
                        entry_point=data.get("entry_point", ""),
                    )
                    found[meta.id] = meta
                except (json.JSONDecodeError, KeyError):
                    pass
        return found

    def load(self, plugin_id: str, metadata: PluginMetadata | None = None) -> Plugin:
        """Load a plugin by ID. Returns the Plugin instance."""
        if plugin_id in self._plugins:
            return self._plugins[plugin_id]

        meta = metadata or self._find_metadata(plugin_id)
        if not meta:
            raise FileNotFoundError(f"Plugin not found: {plugin_id}")

        try:
            plugin = self._instantiate(meta)
            plugin.state = PluginState.LOADED
            self._plugins[plugin_id] = plugin
            return plugin
        except Exception as e:
            error_meta = PluginMetadata(
                id=plugin_id, name=plugin_id, version="0.1.0"
            )
            error_plugin = Plugin(error_meta)
            error_plugin.on_error(e)
            self._plugins[plugin_id] = error_plugin
            raise

    def _find_metadata(self, plugin_id: str) -> PluginMetadata | None:
        discovered = self.discover()
        return discovered.get(plugin_id)

    def _instantiate(self, metadata: PluginMetadata) -> Plugin:
        """Import and instantiate a Plugin subclass."""
        entry = metadata.entry_point
        if not entry:
            return Plugin(metadata)

        # Try importing the module
        module = importlib.import_module(entry)

        # Look for a class that subclasses Plugin
        for name in dir(module):
            obj = getattr(module, name)
            if (
                isinstance(obj, type)
                and issubclass(obj, Plugin)
                and obj is not Plugin
            ):
                return obj(metadata)

        return Plugin(metadata)

    def load_all(self) -> dict[str, Plugin]:
        """Discover and load all available plugins."""
        discovered = self.discover()
        loaded = {}
        for plugin_id, meta in discovered.items():
            try:
                loaded[plugin_id] = self.load(plugin_id, meta)
            except FileNotFoundError:
                pass
        return loaded

    @property
    def plugins(self) -> dict[str, Plugin]:
        return dict(self._plugins)

    def clear(self) -> None:
        self._plugins.clear()
