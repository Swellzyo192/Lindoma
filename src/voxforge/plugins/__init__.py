"""VoxForge Plugin System — extension API for custom actions and sources."""

from voxforge.plugins.base import (
    Plugin,
    PluginConfig,
    PluginState,
    PluginStatus,
    PluginMetadata,
)
from voxforge.plugins.hooks import (
    Hook,
    HookType,
    HookResult,
    HookContext,
    register_hook,
    unregister_hook,
    call_hooks,
)
from voxforge.plugins.loader import PluginLoader
from voxforge.plugins.registry import PluginRegistry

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
