"""Loading, running and unloading plugins."""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import trio

from ellinetircd.plugins import loader
from ellinetircd.plugins.context import PluginContext
from ellinetircd.plugins.types import Language, Plugin, PluginType

if TYPE_CHECKING:
    from ellinetircd.server import Server

logger = logging.getLogger(__name__)

START_TIMEOUT = 10  # how long plugins wait for the plugins they depend on
TEARDOWN_TIMEOUT = 5


@dataclass(eq=False)
class LoadedPlugin:
    plugin: Plugin
    context: PluginContext
    state: str = "pending"  # pending, starting, running, failed, stopped
    error: str | None = None
    scope: trio.CancelScope = field(default_factory=trio.CancelScope)
    finished: trio.Event = field(default_factory=trio.Event)
    exited: trio.Event = field(default_factory=trio.Event)  # the plugin's task is over, bots signed off


class PluginManager:
    def __init__(self, server: Server) -> None:
        self.server = server
        self.languages: list[Language] = []
        self.loaded: dict[str, LoadedPlugin] = {}
        self._nursery: trio.Nursery | None = None

    # -- discovery -------------------------------------------------------------------------------

    def discover(self) -> list[Plugin]:
        """Find every plugin: Python ones first, then those in languages a plugin registered."""
        config = self.server.config
        packages = [loader.CORE_PACKAGE]
        if config.load_test_plugins or config.loglevel.upper() == "DEBUG":
            packages.append(loader.TEST_PACKAGE)
        directories: list[Path] = [d for d in config.plugin_dirs if d.is_dir()]

        found: list[Plugin] = []
        for package in packages:
            found.extend(loader.plugins_from_modules(loader.modules_in_package(package)))
        for directory in directories:
            found.extend(loader.plugins_from_modules(loader.modules_in_directory(directory)))
        return found

    async def start(self, nursery: trio.Nursery) -> None:
        self._nursery = nursery
        config = self.server.config
        found = self.discover()

        # Languages first, they decide which other files are plugins
        for plugin in [p for p in found if p.type is PluginType.LANGUAGE]:
            loaded = self._register(plugin)
            if loaded is not None:
                nursery.start_soon(self._run, loaded)
                with trio.move_on_after(START_TIMEOUT):
                    await loaded.context._ready.wait()  # pyright: ignore[reportPrivateUsage]

        roots: list[Path] = []
        for package in [
            loader.CORE_PACKAGE,
            *([loader.TEST_PACKAGE] if config.load_test_plugins or config.loglevel.upper() == "DEBUG" else []),
        ]:
            directory = loader.package_directory(package)
            if directory is not None:
                roots.append(directory)
        roots.extend(d for d in config.plugin_dirs if d.is_dir())
        for root in roots:
            found.extend(loader.plugins_from_other_files(root, self.languages))

        for plugin in found:
            if plugin.type is not PluginType.LANGUAGE:
                self._register(plugin)

        for loaded in self._start_order():
            nursery.start_soon(self._start_when_dependencies_are_ready, loaded)
        logger.info("Discovered %d plugins.", len(self.loaded))

    def _register(self, plugin: Plugin) -> LoadedPlugin | None:
        if plugin.id in self.loaded:
            logger.debug("Skipping duplicate plugin %s (id=%s)", plugin.name, plugin.id)
            return None
        loaded = LoadedPlugin(plugin, PluginContext(self.server, plugin))
        self.loaded[plugin.id] = loaded
        return loaded

    def _start_order(self) -> list[LoadedPlugin]:
        """The plugins still to start, dependencies first. Plugins with a missing or circular dependency fail."""
        pending = [lp for lp in self.loaded.values() if lp.state == "pending"]
        ordered: list[LoadedPlugin] = []
        visiting: set[str] = set()

        def visit(loaded: LoadedPlugin) -> bool:
            plugin_id = loaded.plugin.id
            if loaded in ordered:
                return True
            if loaded.state == "failed":
                return False
            if plugin_id in visiting:
                self._fail(loaded, "circular dependency")
                return False
            visiting.add(plugin_id)
            ok = True
            for dependency in loaded.plugin.depends:
                other = self.loaded.get(dependency)
                if other is None:
                    self._fail(loaded, f"requires the plugin {dependency!r}, which is not loaded")
                    ok = False
                elif other.state != "running" and other not in pending:
                    self._fail(loaded, f"requires the plugin {dependency!r}, which is {other.state}")
                    ok = False
                elif other in pending and not visit(other):
                    self._fail(loaded, f"requires the plugin {dependency!r}, which failed")
                    ok = False
            visiting.discard(plugin_id)
            if ok and loaded.state != "failed":
                ordered.append(loaded)
            return ok and loaded.state != "failed"

        for loaded in pending:
            visit(loaded)
        return ordered

    def _fail(self, loaded: LoadedPlugin, error: str) -> None:
        if loaded.state != "failed":
            logger.error("Plugin %s not started: %s", loaded.plugin, error)
        loaded.state = "failed"
        loaded.error = error
        loaded.context.release()
        loaded.context._ready.set()  # pyright: ignore[reportPrivateUsage]
        loaded.finished.set()

    # -- running ---------------------------------------------------------------------------------

    async def _start_when_dependencies_are_ready(self, loaded: LoadedPlugin) -> None:
        for dependency in loaded.plugin.depends:
            other = self.loaded[dependency]
            with trio.move_on_after(START_TIMEOUT) as scope:
                await other.context._ready.wait()  # pyright: ignore[reportPrivateUsage]
            if scope.cancelled_caught:
                logger.warning(
                    "Plugin %s is still waiting for %s to be ready, starting anyway", loaded.plugin, other.plugin
                )
            if other.state == "failed":
                self._fail(loaded, f"requires the plugin {dependency!r}, which failed")
                return
        await self._run(loaded)

    async def _run(self, loaded: LoadedPlugin) -> None:
        try:
            await self._run_plugin(loaded)
        finally:
            loaded.exited.set()

    async def _run_plugin(self, loaded: LoadedPlugin) -> None:
        plugin, context = loaded.plugin, loaded.context
        with loaded.scope:
            async with trio.open_nursery() as nursery:
                context._nursery = nursery  # pyright: ignore[reportPrivateUsage]
                loaded.state = "starting"
                try:
                    result = plugin.setup(context)
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    logger.exception("Plugin %s crashed.", plugin)
                    self._fail(loaded, f"crashed: {exc!r}")
                    nursery.cancel_scope.cancel()
                    return
                if loaded.state == "starting":
                    loaded.state = "running"
                context._ready.set()  # pyright: ignore[reportPrivateUsage]
                logger.debug("Plugin %s is running", plugin)
                await trio.sleep_forever()

    # -- stopping --------------------------------------------------------------------------------

    async def unload(self, plugin_id: str) -> bool:
        """Stop a plugin and take back what it registered. Returns False if there is no such plugin."""
        loaded = self.loaded.get(plugin_id)
        if loaded is None:
            return False
        if loaded.state in ("starting", "running") and loaded.plugin.teardown is not None:
            with trio.move_on_after(TEARDOWN_TIMEOUT):
                try:
                    result = loaded.plugin.teardown(loaded.context)
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    logger.exception("Teardown of plugin %s failed", loaded.plugin)
        was_running = loaded.state in ("starting", "running")
        loaded.scope.cancel()
        if was_running:  # let the plugin's task finish, so its bots have signed off when we return
            with trio.move_on_after(TEARDOWN_TIMEOUT):
                await loaded.exited.wait()
        loaded.context.release()
        loaded.state = "stopped"
        loaded.finished.set()
        del self.loaded[plugin_id]
        return True

    async def stop(self) -> None:
        for plugin_id in reversed(list(self.loaded)):
            await self.unload(plugin_id)
