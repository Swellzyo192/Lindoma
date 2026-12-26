"""Lindoma Plugin System — extension API for custom actions and sources."""

from lindoma.plugins.base import (
    Plugin,
    PluginConfig,
    PluginState,
    PluginStatus,
    PluginMetadata,
)
from lindoma.plugins.hooks import (
    Hook,
    HookType,
    HookResult,
    HookContext,
    register_hook,
    unregister_hook,
    call_hooks,
)
from lindoma.plugins.loader import PluginLoader
from lindoma.plugins.registry import PluginRegistry

__all__ = [
    "Plugin",
    "PluginConfig",
    "PluginState",
    "PluginStatus",
    "PluginMetadata",
    "Hook",
    "HookType",
    "HookResult",
    "HookContext",
    "register_hook",
    "unregister_hook",
    "call_hooks",
    "PluginLoader",
    "PluginRegistry",
]
