"""PluginRegistry — central plugin lifecycle manager."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from lindoma.plugins.base import (
    Plugin,
    PluginMetadata,
    PluginState,
    PluginStatus,
)
from lindoma.plugins.hooks import (
    HookContext,
    HookResult,
    HookType,
    call_hooks,
    call_hooks_async,
    register_hook,
    unregister_hook,
)
from lindoma.plugins.loader import PluginLoader


class PluginRegistry:
    """Central registry for managing Lindoma plugins.

    Single point of entry for loading, enabling, disabling,
    and dispatching hooks to all registered plugins.
    """

    def __init__(self, search_dirs: list[Path | str] | None = None):
        self.loader = PluginLoader(search_dirs)
        self._plugins: dict[str, Plugin] = {}
        self._metadata: dict[str, PluginMetadata] = {}
        self._hooks: dict[str, list[HookType]] = {}  # plugin_id -> hook types

    # ---- Discovery & Loading ----

    def discover(self) -> dict[str, PluginMetadata]:
        self._metadata = self.loader.discover()
        return dict(self._metadata)

    def load(self, plugin_id: str) -> Plugin:
        if plugin_id not in self._metadata:
            self.discover()
        meta = self._metadata.get(plugin_id)
        if not meta:
            raise FileNotFoundError(f"Plugin not discovered: {plugin_id}")
        plugin = self.loader.load(plugin_id, meta)
        self._plugins[plugin_id] = plugin
        self._hooks[plugin_id] = []
        return plugin

    def load_all(self) -> dict[str, Plugin]:
        self.discover()
        self._plugins = self.loader.load_all()
        for pid in self._plugins:
            self._hooks.setdefault(pid, [])
        return dict(self._plugins)

    # ---- Enable / Disable ----

    def enable(self, plugin_id: str) -> Plugin:
        plugin = self._plugins.get(plugin_id)
        if not plugin:
            plugin = self.load(plugin_id)
        if plugin.state == PluginState.ENABLED:
            return plugin
        plugin.on_enable()
        self._update_metadata(plugin_id, enabled=True)
        # Dispatch hook
        call_hooks(
            HookType.INSTANCE_CREATED,
            HookContext(
                hook_type=HookType.INSTANCE_CREATED,
                data={"plugin_id": plugin_id, "action": "enable"},
            ),
        )
        return plugin

    def disable(self, plugin_id: str) -> Plugin:
        plugin = self._plugins.get(plugin_id)
        if not plugin:
            raise FileNotFoundError(f"Plugin not loaded: {plugin_id}")
        if plugin.state == PluginState.DISABLED:
            return plugin
        plugin.on_disable()
        self._update_metadata(plugin_id, enabled=False)
        self.unregister_hooks(plugin_id)
        return plugin

    def toggle(self, plugin_id: str) -> Plugin:
        plugin = self._plugins.get(plugin_id)
        if plugin and plugin.state == PluginState.ENABLED:
            return self.disable(plugin_id)
        return self.enable(plugin_id)

    # ---- Hook Registration ----

    def register_hook(
        self,
        plugin_id: str,
        hook_type: HookType,
        callback,
        priority: int = 0,
    ) -> None:
        register_hook(hook_type, callback, plugin_id=plugin_id, priority=priority)
        self._hooks.setdefault(plugin_id, []).append(hook_type)

    def unregister_hooks(self, plugin_id: str) -> int:
        total = 0
        for hook_type in HookType:
            total += unregister_hook(hook_type, plugin_id)
        self._hooks.pop(plugin_id, None)
        return total

    def dispatch(
        self,
        hook_type: HookType,
        context: HookContext | None = None,
    ) -> list[HookResult]:
        return call_hooks(hook_type, context)

    async def dispatch_async(
        self,
        hook_type: HookType,
        context: HookContext | None = None,
    ) -> list[HookResult]:
        return await call_hooks_async(hook_type, context)

    # ---- Query ----

    def get_plugin(self, plugin_id: str) -> Plugin | None:
        return self._plugins.get(plugin_id)

    def get_plugins(self, state: PluginState | None = None) -> dict[str, Plugin]:
        if state is None:
            return dict(self._plugins)
        return {pid: p for pid, p in self._plugins.items() if p.state == state}

    def get_active_plugins(self) -> dict[str, Plugin]:
        return self.get_plugins(PluginState.ENABLED)

    @property
    def plugin_count(self) -> int:
        return len(self._plugins)

    @property
    def active_count(self) -> int:
        return len(self.get_active_plugins())

    # ---- Plugin Management ----

    def remove(self, plugin_id: str) -> bool:
        if plugin_id not in self._plugins:
            return False
        plugin = self._plugins.pop(plugin_id)
        if plugin.state == PluginState.ENABLED:
            plugin.on_disable()
        self.unregister_hooks(plugin_id)
        self._metadata.pop(plugin_id, None)
        self.loader._plugins.pop(plugin_id, None)
        return True

    def clear(self) -> None:
        for pid, plugin in list(self._plugins.items()):
            if plugin.state == PluginState.ENABLED:
                plugin.on_disable()
        for pid in list(self._hooks):
            self.unregister_hooks(pid)
        self._plugins.clear()
        self._hooks.clear()
        self._metadata.clear()
        self.loader.clear()

    # ---- Status ----

    def get_status_report(self) -> list[dict]:
        report = []
        for pid, plugin in self._plugins.items():
            report.append(
                {
                    "id": pid,
                    "name": plugin.name,
                    "state": plugin.state.value,
                    "status": plugin.get_status().value,
                    "error": str(plugin.error) if plugin.error else None,
                    "enabled": plugin.state == PluginState.ENABLED,
                }
            )
        return report

    # ---- Internal ----

    def _update_metadata(self, plugin_id: str, enabled: bool) -> None:
        meta = self._metadata.get(plugin_id)
        if meta:
            # PluginMetadata is frozen, store flag separately
            plugin = self._plugins.get(plugin_id)
            if plugin:
                plugin.config.set("enabled", enabled)
