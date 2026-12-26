"""Tests for the Lindoma Plugin System."""

from __future__ import annotations

import asyncio
import inspect
import os
import tempfile
import pytest
from pathlib import Path
import json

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
    call_hooks_async,
)
from lindoma.plugins.loader import PluginLoader
from lindoma.plugins.registry import PluginRegistry


@pytest.fixture(autouse=True)
def isolated_hook_registry(monkeypatch):
    """The module's test registrations never leak into a later lifecycle."""
    from lindoma.plugins import hooks
    monkeypatch.setattr(hooks, "_hook_registry", {})


# ==================== PluginMetadata ====================

class TestPluginMetadata:
    def test_defaults(self):
        meta = PluginMetadata(id="test", name="Test", version="1.0.0")
        assert meta.description == ""
        assert meta.author == ""
        assert meta.entry_point == ""
        assert meta.enabled is False

    def test_frozen(self):
        meta = PluginMetadata(id="test", name="Test", version="1.0.0")
        with pytest.raises(Exception):
            meta.id = "new"


# ==================== PluginConfig ====================

class TestPluginConfig:
    def test_default_empty(self):
        config = PluginConfig()
        assert config.get("x") is None
        assert config.get("x", "default") == "default"

    def test_set_get(self):
        config = PluginConfig()
        config.set("key", "value")
        assert config.get("key") == "value"

    def test_has(self):
        config = PluginConfig()
        config.set("k", 1)
        assert config.has("k") is True
        assert config.has("missing") is False

    def test_remove(self):
        config = PluginConfig()
        config.set("k", 1)
        assert config.remove("k") is True
        assert config.has("k") is False
        assert config.remove("missing") is False

    def test_clear(self):
        config = PluginConfig()
        config.set("a", 1)
        config.set("b", 2)
        config.clear()
        assert config.has("a") is False
        assert config.has("b") is False

    def test_to_dict(self):
        config = PluginConfig(data={"k": "v"})
        assert config.to_dict() == {"k": "v"}

    def test_from_dict(self):
        config = PluginConfig.from_dict({"k": 42})
        assert config.get("k") == 42

    def test_opaque_values_are_preserved(self):
        value = object()
        configuration = PluginConfig.from_dict({"custom": value})
        assert configuration.get("custom") is value
        assert configuration.get("missing", value) is value
        assert configuration.to_dict()["custom"] is value
        configuration.set("another", value)
        assert configuration.get("another") is value


# ==================== Plugin Base ====================

class TestPluginBase:
    def test_initial_state(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        assert plugin.state == PluginState.DISCOVERED
        assert plugin.id == "p"
        assert plugin.name == "P"
        assert plugin.error is None

    def test_enable_disable(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        plugin.on_enable()
        assert plugin.state == PluginState.ENABLED
        plugin.on_disable()
        assert plugin.state == PluginState.DISABLED

    def test_error_handling(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        err = ValueError("test error")
        plugin.on_error(err)
        assert plugin.error is err
        assert plugin.state == PluginState.ERROR

    def test_status_active(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        plugin.on_enable()
        assert plugin.get_status() == PluginStatus.ACTIVE

    def test_status_inactive(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        assert plugin.get_status() == PluginStatus.UNKNOWN

    def test_status_error(self):
        meta = PluginMetadata(id="p", name="P", version="0.1")
        plugin = Plugin(meta)
        plugin.on_error(ValueError("e"))
        assert plugin.get_status() == PluginStatus.ERROR

    def test_repr(self):
        meta = PluginMetadata(id="p", name="MyPlugin", version="1.0")
        plugin = Plugin(meta)
        assert "MyPlugin" in repr(plugin)


class CustomTestPlugin(Plugin):
    def on_enable(self):
        super().on_enable()
        self.config.set("enabled_count", self.config.get("enabled_count", 0) + 1)


class TestCustomPlugin:
    def test_custom_plugin_enabled(self):
        meta = PluginMetadata(id="custom", name="Custom", version="1.0")
        plugin = CustomTestPlugin(meta)
        plugin.on_enable()
        assert plugin.state == PluginState.ENABLED
        assert plugin.config.get("enabled_count") == 1


# ==================== Hooks ====================

class TestHookContext:
    def test_creation(self):
        ctx = HookContext(hook_type=HookType.PRE_SPEAK)
        assert ctx.hook_type == HookType.PRE_SPEAK
        assert ctx.data == {}

    def test_with_data(self):
        ctx = HookContext(hook_type=HookType.POST_SPEAK, data={"a": 1})
        new_ctx = ctx.with_data(b=2)
        assert new_ctx.data == {"a": 1, "b": 2}
        assert ctx.data == {"a": 1}  # original unchanged

    def test_get(self):
        ctx = HookContext(hook_type=HookType.PRE_SPEAK, data={"k": "v"})
        assert ctx.get("k") == "v"
        assert ctx.get("missing", "default") == "default"


class TestHookCallback:
    def test_sync_hook(self):
        results = []
        def cb(ctx):
            results.append(ctx.hook_type)
        hook = Hook(
            hook_type=HookType.PRE_SPEAK,
            callback=cb,
            plugin_id="test",
        )
        ctx = HookContext(hook_type=HookType.PRE_SPEAK)
        result = hook(ctx)
        assert result.success is True
        assert result.output is None
        assert len(results) == 1

    def test_hook_with_error(self):
        def cb(_):
            raise RuntimeError("boom")
        hook = Hook(
            hook_type=HookType.PRE_SPEAK,
            callback=cb,
            plugin_id="test",
        )
        result = hook(HookContext(hook_type=HookType.PRE_SPEAK))
        assert result.success is False
        assert isinstance(result.error, RuntimeError)


class TestHookRegistry:
    def setup_method(self):
        # Clear global registry
        from lindoma.plugins import hooks
        hooks._hook_registry.clear()

    def test_register_and_call(self):
        results = []
        def cb(ctx):
            results.append(ctx.hook_type)
        register_hook(HookType.PRE_SPEAK, cb, plugin_id="p1")
        call_hooks(HookType.PRE_SPEAK, HookContext(hook_type=HookType.PRE_SPEAK))
        assert len(results) == 1

    def test_priority_order(self):
        order = []
        def make_cb(name):
            def cb(_):
                order.append(name)
            return cb
        register_hook(HookType.CUSTOM, make_cb("low"), plugin_id="p1", priority=10)
        register_hook(HookType.CUSTOM, make_cb("high"), plugin_id="p2", priority=1)
        register_hook(HookType.CUSTOM, make_cb("normal"), plugin_id="p3", priority=5)
        call_hooks(HookType.CUSTOM, HookContext(hook_type=HookType.CUSTOM))
        assert order == ["high", "normal", "low"]

    def test_unregister(self):
        results = []
        def cb(_):
            results.append(1)
        register_hook(HookType.CUSTOM, cb, plugin_id="p1")
        assert len(call_hooks(HookType.CUSTOM, HookContext(hook_type=HookType.CUSTOM))) == 1
        count = unregister_hook(HookType.CUSTOM, "p1")
        assert count == 1
        assert len(call_hooks(HookType.CUSTOM, HookContext(hook_type=HookType.CUSTOM))) == 0

    @pytest.mark.asyncio
    async def test_async_hooks(self):
        results = []
        async def cb(ctx):
            await asyncio.sleep(0)
            results.append(ctx.hook_type)
            return "async_result"
        register_hook(HookType.POST_SPEAK, cb, plugin_id="p1")
        results_list = await call_hooks_async(HookType.POST_SPEAK, HookContext(hook_type=HookType.POST_SPEAK))
        assert len(results) == 1
        assert results_list[0].output == "async_result"


    def test_sync_dispatch_rejects_and_closes_coroutine(self):
        seen = []

        async def async_callback():
            seen.append("async-ran")

        pending = async_callback()
        register_hook(HookType.CUSTOM, lambda _: pending, plugin_id="async")
        register_hook(HookType.CUSTOM, lambda _: seen.append("sync-ran"), plugin_id="sync")
        first, second = call_hooks(HookType.CUSTOM)
        assert not first.success
        assert isinstance(first.error, TypeError)
        assert first.output is None
        assert inspect.getcoroutinestate(pending) == inspect.CORO_CLOSED
        assert second.success and seen == ["sync-ran"]

    @pytest.mark.asyncio
    async def test_async_dispatch_continues_after_sync_and_async_failures(self):
        def sync_failure(_):
            raise ValueError("sync")

        async def async_failure(_):
            raise ValueError("async")

        class Awaitable:
            def __await__(self):
                async def value():
                    return 42
                return value().__await__()

        register_hook(HookType.CUSTOM, sync_failure, plugin_id="sync_failure")
        register_hook(HookType.CUSTOM, async_failure, plugin_id="async_failure")
        register_hook(HookType.CUSTOM, lambda _: Awaitable(), plugin_id="awaitable")
        results = await call_hooks_async(HookType.CUSTOM)
        assert [r.success for r in results] == [False, False, True]
        assert all(isinstance(r.error, ValueError) for r in results[:2])
        assert results[-1].output == 42


# ==================== PluginLoader ====================

class TestPluginLoader:
    def test_discover_empty(self):
        loader = PluginLoader(search_dirs=[])
        found = loader.discover()
        assert found == {}

    def test_load_all_empty(self):
        loader = PluginLoader(search_dirs=[])
        plugins = loader.load_all()
        assert plugins == {}

    def test_load_nonexistent(self):
        loader = PluginLoader()
        with pytest.raises(FileNotFoundError):
            loader.load("nonexistent")

    def test_discover_creates_conventional_metadata(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "test_plugin"
            plugin_dir.mkdir()
            loader = PluginLoader(search_dirs=[tmpdir])
            found = loader.discover()
            assert "test_plugin" in found
            meta = found["test_plugin"]
            assert meta.name == "test_plugin"
            assert meta.version == "0.1.0"

    def test_discover_reads_manifest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "manifest_plugin"
            plugin_dir.mkdir()
            manifest = {
                "id": "mp",
                "name": "Manifest Plugin",
                "version": "2.0.0",
                "description": "A test plugin",
                "author": "Test Author",
                "entry_point": "lindoma.plugins.test",
            }
            (plugin_dir / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
            loader = PluginLoader(search_dirs=[tmpdir])
            found = loader.discover()
            assert "mp" in found
            assert found["mp"].name == "Manifest Plugin"
            assert found["mp"].version == "2.0.0"


# ==================== PluginRegistry ====================

class TestPluginRegistry:
    def test_initial_state(self):
        registry = PluginRegistry()
        assert registry.plugin_count == 0
        assert registry.active_count == 0

    def test_discover_and_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "disc_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({
                    "id": "dp",
                    "name": "Discoverable",
                    "version": "1.0",
                }),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("dp")
            assert registry.plugin_count == 1
            plugin = registry.get_plugin("dp")
            assert plugin.name == "Discoverable"

    def test_enable_disable(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "ed_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "ed", "name": "ED", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("ed")
            plugin = registry.enable("ed")
            assert plugin.state == PluginState.ENABLED
            assert registry.active_count == 1
            plugin = registry.disable("ed")
            assert plugin.state == PluginState.DISABLED
            assert registry.active_count == 0

    def test_toggle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "tog_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "tg", "name": "Tog", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("tg")
            registry.enable("tg")
            registry.toggle("tg")
            assert registry.get_plugin("tg").state == PluginState.DISABLED
            registry.toggle("tg")
            assert registry.get_plugin("tg").state == PluginState.ENABLED

    def test_hook_registration(self):
        registry = PluginRegistry()
        results = []
        registry.register_hook(
            "p1", HookType.PRE_SPEAK,
            lambda ctx: results.append(1),
        )
        registry.dispatch(HookType.PRE_SPEAK, HookContext(hook_type=HookType.PRE_SPEAK))
        assert len(results) == 1

    def test_get_active_plugins(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "act_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "ap", "name": "AP", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("ap")
            registry.enable("ap")
            assert len(registry.get_active_plugins()) == 1

    def test_remove(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "rm_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "rm", "name": "RM", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("rm")
            registry.enable("rm")
            assert registry.remove("rm") is True
            assert registry.plugin_count == 0
            assert registry.remove("nonexistent") is False

    def test_clear(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "cl_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "cl", "name": "CL", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("cl")
            registry.enable("cl")
            registry.clear()
            assert registry.plugin_count == 0
            assert registry.active_count == 0

    def test_status_report(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "sr_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "sr", "name": "SR", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("sr")
            registry.enable("sr")
            report = registry.get_status_report()
            assert len(report) == 1
            assert report[0]["id"] == "sr"
            assert report[0]["status"] == "active"
            assert report[0]["enabled"] is True

    def test_get_plugins_by_state(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            for name in ["a", "b"]:
                plugin_dir = Path(tmpdir) / f"{name}_plugin"
                plugin_dir.mkdir()
                (plugin_dir / "plugin.json").write_text(
                    json.dumps({"id": name, "name": name, "version": "1.0"}),
                    encoding="utf-8",
                )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("a")
            registry.load("b")
            registry.enable("a")
            assert len(registry.get_plugins(PluginState.ENABLED)) == 1
            assert len(registry.get_plugins(PluginState.LOADED)) == 1
            assert len(registry.get_plugins()) == 2


# ==================== Integration ====================

class TestPluginIntegration:
    def test_full_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "full_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "fp", "name": "Full", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            # Discover
            registry.discover()
            assert "fp" in registry._metadata
            # Load
            plugin = registry.load("fp")
            assert plugin.state == PluginState.LOADED
            # Enable
            plugin = registry.enable("fp")
            assert plugin.state == PluginState.ENABLED
            assert registry.active_count == 1
            # Hook
            called = []
            registry.register_hook("fp", HookType.POST_SPEAK, lambda ctx: called.append(1))
            [result] = registry.dispatch(HookType.POST_SPEAK, HookContext(hook_type=HookType.POST_SPEAK))
            assert result.plugin_id == "fp" and result.success
            assert len(called) == 1
            # Disable
            plugin = registry.disable("fp")
            assert plugin.state == PluginState.DISABLED
            # Status report
            report = registry.get_status_report()
            assert report[0]["status"] == "inactive"

    def test_hook_unregistration_on_disable(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_dir = Path(tmpdir) / "hu_plugin"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps({"id": "hu", "name": "HU", "version": "1.0"}),
                encoding="utf-8",
            )
            registry = PluginRegistry(search_dirs=[tmpdir])
            registry.discover()
            registry.load("hu")
            registry.register_hook("hu", HookType.PRE_SPEAK, lambda ctx: None)
            registry.disable("hu")
            # Hook should be removed; check only for hu's hooks
            from lindoma.plugins import hooks
            hooks_results = hooks.call_hooks(
                HookType.PRE_SPEAK,
                HookContext(hook_type=HookType.PRE_SPEAK),
            )
            hu_results = [r for r in hooks_results if r.plugin_id == "hu"]
            assert len(hu_results) == 0
