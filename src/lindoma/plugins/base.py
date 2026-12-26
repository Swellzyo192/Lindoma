"""Plugin base classes, metadata, and state management."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum, auto
from collections.abc import Mapping


class PluginState(Enum):
    """Lifecycle state of a plugin."""
    DISCOVERED = auto()
    LOADED = auto()
    ENABLED = auto()
    DISABLED = auto()
    ERROR = auto()


class PluginStatus(Enum):
    """Human-readable status."""
    UNKNOWN = "unknown"
    ACTIVE = "active"
    INACTIVE = "inactive"
    ERROR = "error"
    NOT_FOUND = "not found"


@dataclass(frozen=True)
class PluginMetadata:
    """Immutable metadata about a plugin."""
    id: str
    name: str
    version: str
    description: str = ""
    author: str = ""
    entry_point: str = ""
    enabled: bool = False


@dataclass
class PluginConfig:
    """Mutable plugin configuration. Consumers narrow values before using them."""
    data: dict[str, object] = field(default_factory=dict)

    def get(self, key: str, default: object = None) -> object:
        return self.data.get(key, default)

    def set(self, key: str, value: object) -> None:
        self.data[key] = value

    def has(self, key: str) -> bool:
        return key in self.data

    def remove(self, key: str) -> bool:
        if key in self.data:
            del self.data[key]
            return True
        return False

    def clear(self) -> None:
        self.data.clear()

    def to_dict(self) -> dict[str, object]:
        return dict(self.data)

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> PluginConfig:
        return cls(data=dict(data))


class Plugin:
    """Base class for Lindoma plugins.

    Subclass and override lifecycle hooks:
    - on_enable(): Called when plugin is enabled
    - on_disable(): Called when plugin is disabled
    - on_error(error: Exception): Called on plugin error
    - get_status() -> PluginStatus: Return current status
    """

    def __init__(self, metadata: PluginMetadata) -> None:
        self.metadata = metadata
        self.state = PluginState.DISCOVERED
        self.config = PluginConfig()
        self._error: Exception | None = None

    @property
    def id(self) -> str:
        return self.metadata.id

    @property
    def name(self) -> str:
        return self.metadata.name

    @property
    def error(self) -> Exception | None:
        return self._error

    # ---- Lifecycle hooks (override in subclasses) ----

    def on_enable(self) -> None:
        """Called when the plugin is enabled."""
        self.state = PluginState.ENABLED

    def on_disable(self) -> None:
        """Called when the plugin is disabled."""
        self.state = PluginState.DISABLED

    def on_error(self, error: Exception) -> None:
        """Called when an error occurs."""
        self._error = error
        self.state = PluginState.ERROR

    # ---- Status ----

    def get_status(self) -> PluginStatus:
        """Return the current status."""
        if self._error:
            return PluginStatus.ERROR
        if self.state == PluginState.ENABLED:
            return PluginStatus.ACTIVE
        if self.state == PluginState.DISABLED:
            return PluginStatus.INACTIVE
        return PluginStatus.UNKNOWN

    # ---- String representation ----

    def __repr__(self) -> str:
        return f"<Plugin:{self.name} state={self.state.value}>"
