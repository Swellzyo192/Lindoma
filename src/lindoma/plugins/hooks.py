"""Hook system — typed callback registration and dispatch."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any


class HookType(Enum):
    """Types of hooks Lindoma supports."""

    # TTS lifecycle
    PRE_SPEAK = auto()
    POST_SPEAK = auto()
    INSTANCE_CREATED = auto()
    INSTANCE_DELETED = auto()

    # Chat
    ON_CHAT_MESSAGE = auto()
    ON_SUBSCRIPTION = auto()

    # Queue
    QUEUE_MODIFIED = auto()
    QUEUE_CLEARED = auto()

    # Settings
    SETTINGS_CHANGED = auto()

    # Custom
    CUSTOM = auto()


# Type alias for hook callbacks
HookCallback = Callable[..., Any]


@dataclass(frozen=True)
class HookContext:
    """Context passed to a hook callback. Immutable."""

    hook_type: HookType
    data: dict[str, Any] = field(default_factory=dict)
    plugin_id: str = ""

    def with_data(self, **kwargs) -> HookContext:
        """Return a copy with additional data."""
        new_data = dict(self.data)
        new_data.update(kwargs)
        return HookContext(
            hook_type=self.hook_type,
            data=new_data,
            plugin_id=self.plugin_id,
        )

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


@dataclass(frozen=True)
class HookResult:
    """Result of a hook dispatch."""

    hook_type: HookType
    plugin_id: str
    success: bool
    output: Any = None
    error: Exception | None = None


@dataclass
class Hook:
    """A registered hook with its callback and metadata."""

    hook_type: HookType
    callback: HookCallback
    plugin_id: str
    priority: int = 0  # Lower = earlier execution

    def __call__(self, context: HookContext) -> HookResult:
        try:
            output = self.callback(context)
            return HookResult(
                hook_type=self.hook_type,
                plugin_id=self.plugin_id,
                success=True,
                output=output,
            )
        except Exception as e:
            return HookResult(
                hook_type=self.hook_type,
                plugin_id=self.plugin_id,
                success=False,
                error=e,
            )


# Global hook registry: HookType -> list[Hook]
_hook_registry: dict[HookType, list[Hook]] = {}


def register_hook(
    hook_type: HookType,
    callback: HookCallback,
    plugin_id: str = "",
    priority: int = 0,
) -> Hook:
    """Register a callback for a hook type."""
    hook = Hook(
        hook_type=hook_type,
        callback=callback,
        plugin_id=plugin_id,
        priority=priority,
    )
    _hook_registry.setdefault(hook_type, []).append(hook)
    return hook


def unregister_hook(hook_type: HookType, plugin_id: str) -> int:
    """Remove all hooks from a plugin. Returns count removed."""
    hooks = _hook_registry.get(hook_type, [])
    before = len(hooks)
    _hook_registry[hook_type] = [h for h in hooks if h.plugin_id != plugin_id]
    return before - len(_hook_registry[hook_type])


def call_hooks(
    hook_type: HookType,
    context: HookContext | None = None,
) -> list[HookResult]:
    """Execute all registered hooks for a type. Synchronous."""
    context = context or HookContext(hook_type=hook_type)
    hooks = sorted(
        _hook_registry.get(hook_type, []),
        key=lambda h: h.priority,
    )
    results = []
    for hook in hooks:
        results.append(hook(context))
    return results


async def call_hooks_async(
    hook_type: HookType,
    context: HookContext | None = None,
) -> list[HookResult]:
    """Execute all registered hooks. Awaits coroutines."""
    context = context or HookContext(hook_type=hook_type)
    hooks = sorted(
        _hook_registry.get(hook_type, []),
        key=lambda h: h.priority,
    )
    results = []
    for hook in hooks:
        output = hook.callback(context)
        if asyncio.iscoroutine(output):
            try:
                result = await output
                results.append(
                    HookResult(
                        hook_type=hook_type,
                        plugin_id=hook.plugin_id,
                        success=True,
                        output=result,
                    )
                )
            except Exception as e:
                results.append(
                    HookResult(
                        hook_type=hook_type,
                        plugin_id=hook.plugin_id,
                        success=False,
                        error=e,
                    )
                )
        else:
            results.append(
                HookResult(
                    hook_type=hook_type,
                    plugin_id=hook.plugin_id,
                    success=True,
                    output=output,
                )
            )
    return results
