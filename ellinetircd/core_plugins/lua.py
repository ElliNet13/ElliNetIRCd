"""Lua plugins (``.lua`` files), run with lupa."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from ellinetircd.commands.registry import ACTIVE, ANYTIME, REGISTERED, REGISTERING, CommandCall
from ellinetircd.plugins import Language, Plugin, PluginContext, PluginType
from ellinetircd.user import Phase

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.LANGUAGE
PLUGIN_NAME = "Lua"
PLUGIN_ID = "Lua"

_RUNTIMES = ("lupa.luajit21", "lupa.lua55", "lupa.lua54", "lupa.lua53", "lupa.lua52", "lupa.lua51")


def _runtime_module() -> Any:
    for name in _RUNTIMES:
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
    raise ImportError("lupa has no Lua runtime installed")


def _lua_getattr(obj: Any, name: str) -> Any:
    """
    What Lua sees when it reads an attribute of a Python object. Methods are handed over as plain functions
    that accept (and drop) the explicit ``self`` of ``obj:method()``. Lupa does that itself only for the method
    type of the interpreter, which is not what compiled programs (Nuitka) have, so do it here for both.
    """
    value = getattr(obj, name)
    if callable(value) and not isinstance(value, type) and getattr(value, "__self__", None) is obj:

        def method(*args: Any) -> Any:
            if args and args[0] is obj:
                args = args[1:]
            return value(*args)

        return method
    return value


def _lua_setattr(obj: Any, name: str, value: Any) -> None:
    setattr(obj, name, value)


_PHASES = {"registering": REGISTERING, "active": ACTIVE, "registered": REGISTERED, "anytime": ANYTIME}


class LuaCall:
    """The command call as a Lua handler sees it: ``call.user``, ``call.args`` (1-based), ``call:reply(text)``."""

    def __init__(self, lua: Any, call: CommandCall) -> None:
        self.user = call.user
        self.server = call.server
        self.command = call.command
        self.args = lua.table_from(list(call.params))
        self.count = len(call.params)

    def reply(self, text: str) -> None:
        self.user.notice(text)


class LuaContext:
    """
    The plugin context for Lua. Lua cannot await, so handlers are plain functions and can use
    everything that does not wait: ``user:notice(...)``, ``user:send_from_server(...)``, channels, the events.
    """

    def __init__(self, lua: Any, context: PluginContext) -> None:
        self._lua = lua
        self._context = context
        self.server = context.server
        self.plugin_id = context.plugin.id

    def command(
        self,
        name: str,
        function: Callable[[LuaCall], Any],
        min_params: int = 0,
        oper_only: bool = False,
        phases: str = "active",
        help: str = "",
    ) -> None:
        lua = self._lua

        def handler(call: CommandCall) -> None:
            function(LuaCall(lua, call))

        self._context.command(
            name, handler, min_params=min_params, oper_only=oper_only, phases=_PHASES.get(phases, ACTIVE), help=help
        )

    def on(self, event_name: str, function: Callable[[Any], Any], priority: int = 0) -> None:
        self._context.on(event_name, function, priority=priority)

    def add_capability(self, name: str, value: str | None = None) -> None:
        self._context.add_capability(name, value)

    def add_isupport(self, token: str, value: str | None = None) -> None:
        self._context.add_isupport(token, value)

    def add_channel_mode(self, letter: str, description: str) -> None:
        self._context.add_channel_mode(letter, description)

    def add_user_mode(self, letter: str, description: str, self_settable: bool = True) -> None:
        self._context.add_user_mode(letter, description, self_settable=self_settable)

    def every(self, seconds: float, function: Callable[[], Any]) -> None:
        self._context.every(seconds, function)

    def reserve_nick(self, nick: str) -> None:
        self._context.reserve_nick(nick)

    def log(self, text: str) -> None:
        self._context.logger.info(text)

    def ready(self) -> None:
        self._context.ready()


class LuaLanguage(Language):
    def check(self, file_extension: str) -> bool:
        return file_extension == ".lua"

    def create_plugin(self, code: str, filename: str = "No name") -> Plugin:
        lupa = _runtime_module()
        lua = lupa.LuaRuntime(unpack_returned_tuples=True, attribute_handlers=(_lua_getattr, _lua_setattr))
        enums = lua.table_from(
            {
                "PluginType": lua.table_from({member.name: member for member in PluginType}),
                "Phase": lua.table_from({member.name: member for member in Phase}),
            }
        )
        lua.globals().Enum = enums
        lua.execute(code)
        env = lua.globals()

        def lua_function(name: str) -> Callable[..., Any] | None:
            value = env[name]
            return value if callable(value) else None

        setup_function = lua_function("setup")
        teardown_function = lua_function("teardown")
        if setup_function is None:
            raise ValueError(f"{filename}: a Lua plugin must define a setup(context) function")

        def setup(context: PluginContext) -> None:
            setup_function(LuaContext(lua, context))

        def teardown(context: PluginContext) -> None:
            if teardown_function is not None:
                teardown_function(LuaContext(lua, context))

        module = SimpleNamespace(
            __name__=filename,
            PLUGIN_NAME=env["PLUGIN_NAME"],
            PLUGIN_ID=env["PLUGIN_ID"],
            PLUGIN_TYPE=env["PLUGIN_TYPE"] or PluginType.GENERIC,
            PLUGIN_VERSION=env["PLUGIN_VERSION"] or "0",
            PLUGIN_DEPENDS=list(env["PLUGIN_DEPENDS"].values()) if env["PLUGIN_DEPENDS"] else [],
            setup=setup,
            teardown=teardown,
        )
        return Plugin.from_module(module, source=filename)


async def setup(context: PluginContext) -> None:
    try:
        _runtime_module()
    except ImportError:
        context.logger.warning("lupa is not installed, Lua plugins are disabled")
        return
    context.add_language(LuaLanguage(context))
