"""Lindoma Plugin System — extension API for custom actions and sources."""

from lindoma.plugins.base import (
    Plugin,
    PluginConfig,
    PluginMetadata,
    PluginState,
    PluginStatus,
)
from lindoma.plugins.hooks import (
    Hook,
    HookContext,
    HookResult,
    HookType,
    call_hooks,
    register_hook,
    unregister_hook,
)
from lindoma.plugins.loader import PluginLoader
from lindoma.plugins.registry import PluginRegistry

__all__ = [
    "Hook",
    "HookContext",
    "HookResult",
    "HookType",
    "Plugin",
    "PluginConfig",
    "PluginLoader",
    "PluginMetadata",
    "PluginRegistry",
    "PluginState",
    "PluginStatus",
    "call_hooks",
    "register_hook",
    "unregister_hook",
]
