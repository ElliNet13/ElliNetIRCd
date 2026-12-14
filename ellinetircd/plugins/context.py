"""What a plugin receives in ``setup(context)``: everything it can do to the server."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, overload

import trio

from ellinetircd.bot_name import validate_bot_nick
from ellinetircd.commands.registry import ACTIVE, Command, CommandHandler
from ellinetircd.events import EVENT_TYPES, Event, Handler
from ellinetircd.plugins.types import Language, Plugin
from ellinetircd.protocol.text import fold
from ellinetircd.user import Bot, Phase

if TYPE_CHECKING:
    from ellinetircd.server import Server

logger = logging.getLogger(__name__)


class PluginContext:
    """
    The plugin's handle on the server. Everything a plugin registers through it (commands,
    event handlers, capabilities, modes...) is taken back when the plugin is unloaded.
    """

    def __init__(self, server: Server, plugin: Plugin) -> None:
        self.server = server
        self.plugin = plugin
        self.logger = logging.getLogger(f"ellinetircd.plugin.{plugin.id}")
        self._nursery: trio.Nursery | None = None
        self._ready = trio.Event()
        self._undo: list[Callable[[], object]] = []

    # -- plugin information ----------------------------------------------------------------------

    @property
    def config(self) -> Mapping[str, Any]:
        """The ``[plugins.<id>]`` table of the configuration file."""
        return self.server.config.plugins.get(self.plugin.id, {})

    @property
    def data_dir(self) -> Path:
        """A directory of the plugin's own for its files, created on first use."""
        path = self.server.config.data_dir / "plugins" / self.plugin.id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def ready(self) -> None:
        """Tell plugins that depend on this one that it is set up (``setup`` returning does it too)."""
        if not self._ready.is_set():
            logger.info("Plugin %s started", self.plugin)
        self._ready.set()

    # -- commands --------------------------------------------------------------------------------

    @overload
    def command(self, name: CommandHandler, /) -> CommandHandler: ...

    @overload
    def command(
        self,
        name: str,
        handler: CommandHandler,
        *,
        min_params: int = ...,
        phases: frozenset[Phase] = ...,
        oper_only: bool = ...,
        help: str = ...,
        override: bool = ...,
    ) -> CommandHandler: ...

    @overload
    def command(
        self,
        name: str,
        handler: None = ...,
        *,
        min_params: int = ...,
        phases: frozenset[Phase] = ...,
        oper_only: bool = ...,
        help: str = ...,
        override: bool = ...,
    ) -> Callable[[CommandHandler], CommandHandler]: ...

    def command(
        self,
        name: str | CommandHandler,
        handler: CommandHandler | None = None,
        *,
        min_params: int = 0,
        phases: frozenset[Phase] = ACTIVE,
        oper_only: bool = False,
        help: str = "",
        override: bool = False,
    ) -> CommandHandler | Callable[[CommandHandler], CommandHandler]:
        """
        Add a command clients can send. The handler receives a ``CommandCall``::

            @context.command("HELLO", min_params=1)
            async def hello(call):
                call.user.notice(f"Hello {call.param(0)}")

        ``@context.command`` on its own uses the upper-cased name of the function.
        """
        if callable(name):
            return self.command(name.__name__.upper())(name)

        def register(func: CommandHandler) -> CommandHandler:
            self.server.commands.add(
                Command(name, func, min_params, phases, oper_only, help, owner=self.plugin.id), override=override
            )
            command_name = name.upper()
            self._undo.append(lambda: self.server.commands.remove(command_name))
            return func

        return register(handler) if handler is not None else register

    # -- events ----------------------------------------------------------------------------------

    def on[E: Event](self, event_type: type[E] | str, handler: Handler[E] | None = None, *, priority: int = 0) -> Any:
        """
        Subscribe to an event (a class from ``ellinetircd.events`` or its name), also as a decorator::

            @context.on(UserJoined)
            async def greet(event):
                ...
        """
        resolved: type[Event]
        if isinstance(event_type, str):
            if event_type not in EVENT_TYPES:
                raise ValueError(f"Unknown event {event_type!r}, known events: {', '.join(sorted(EVENT_TYPES))}")
            resolved = EVENT_TYPES[event_type]
        else:
            resolved = event_type

        def subscribe(func: Handler[Any]) -> Handler[Any]:
            self._undo.append(self.server.events.subscribe(resolved, func, priority=priority, owner=self.plugin.id))
            return func

        return subscribe(handler) if handler is not None else subscribe

    # -- protocol extensions ---------------------------------------------------------------------

    def add_capability(self, name: str, value: str | None = None) -> None:
        """Offer an IRCv3 capability. Clients with cap-notify are told right away."""
        self.server.capabilities.add(name, value)
        self._undo.append(lambda: self.server.capabilities.remove(name))

    def add_isupport(self, token: str, value: str | None = None) -> None:
        """Add a token to the RPL_ISUPPORT (005) the clients receive when they connect."""
        self.server.extra_isupport[token] = value
        self._undo.append(lambda: self.server.extra_isupport.pop(token, None))

    def add_channel_mode(self, letter: str, description: str) -> None:
        """
        Add a channel mode without a parameter. The server stores and shows it, enforcing it
        is up to the plugin (see the ``UserJoining`` and ``MessageSending`` events).
        """
        if len(letter) != 1 or not letter.isalpha() or letter in "ovbkl" or letter in self.server.channel_flag_modes:
            raise ValueError(f"Channel mode {letter!r} is taken or invalid")
        self.server.channel_flag_modes[letter] = description
        self._undo.append(lambda: self.server.channel_flag_modes.pop(letter, None))

    def add_user_mode(self, letter: str, description: str, *, self_settable: bool = True) -> None:
        """Add a user mode. Users can set it on themselves if ``self_settable``, operators always can."""
        if len(letter) != 1 or not letter.isalpha() or letter in self.server.user_modes:
            raise ValueError(f"User mode {letter!r} is taken or invalid")
        self.server.user_modes[letter] = description
        if self_settable:
            self.server.self_settable_user_modes.add(letter)

        def undo() -> None:
            self.server.user_modes.pop(letter, None)
            self.server.self_settable_user_modes.discard(letter)

        self._undo.append(undo)

    def reserve_nick(self, nick: str) -> None:
        """Nobody but bots can use this nickname."""
        key = fold(nick)
        if key in self.server.reserved_nicks:
            return
        self.server.reserve_nick(nick)
        self._undo.append(lambda: self.server.reserved_nicks.discard(key))

    # -- bots, tasks, sharing --------------------------------------------------------------------

    def create_bot(self, nick: str, realname: str = "ElliNetIRCd bot") -> Bot:
        """A bot user living in the server. Use it with ``async with`` so it signs on, and off at the end."""
        validate_bot_nick(self.server, nick)
        return Bot(self.server, nick, realname)

    def spawn(self, function: Callable[..., Awaitable[None]], *args: Any) -> None:
        """Run a task for as long as the plugin is loaded. A crash is logged and does not hurt the server."""
        if self._nursery is None:
            raise RuntimeError("The plugin is not running yet")

        async def guarded() -> None:
            try:
                await function(*args)
            except Exception:
                self.logger.exception("A task of plugin %s crashed", self.plugin)

        self._nursery.start_soon(guarded)

    def every(self, seconds: float, function: Callable[[], Awaitable[None] | None]) -> None:
        """Call ``function`` every ``seconds`` seconds, for as long as the plugin is loaded."""

        async def loop() -> None:
            while True:
                await trio.sleep(seconds)
                try:
                    result = function()
                    if inspect.isawaitable(result):
                        await result
                except Exception:
                    self.logger.exception("Timer of plugin %s failed", self.plugin)

        self.spawn(loop)

    def provide(self, name: str, service: object) -> None:
        """Share an object with the other plugins, who get it with :meth:`service`."""
        self.server.services[name] = service
        self._undo.append(lambda: self.server.services.pop(name, None))

    def service(self, name: str) -> Any | None:
        return self.server.services.get(name)

    def add_language(self, language: Language) -> None:
        """Teach the server to load plugins written in another language (LANGUAGE plugins)."""
        self.server.plugins.languages.append(language)
        self._undo.append(lambda: self.server.plugins.languages.remove(language))

    # -- unloading -------------------------------------------------------------------------------

    def release(self) -> None:
        """Take back everything the plugin registered."""
        for undo in reversed(self._undo):
            try:
                undo()
            except Exception:
                self.logger.exception("Could not undo a registration of %s", self.plugin)
        self._undo.clear()
        self.server.commands.remove_owner(self.plugin.id)
        self.server.events.remove_owner(self.plugin.id)


# Names the contexts had in 1.x, they were three classes and are one now
GenericContext = CommandContext = LanguageContext = PluginContext
