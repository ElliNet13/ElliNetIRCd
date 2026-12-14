"""Commands a client can send, and the registry that maps names to handlers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, overload

from ellinetircd.protocol.message import Message
from ellinetircd.user import Phase, User

if TYPE_CHECKING:
    from ellinetircd.server import Server

# Where a command may be used
REGISTERING = frozenset({Phase.REGISTERING})
ACTIVE = frozenset({Phase.ACTIVE})
REGISTERED = frozenset({Phase.UNIDENTIFIED, Phase.ACTIVE})
ANYTIME = frozenset({Phase.REGISTERING, Phase.UNIDENTIFIED, Phase.ACTIVE})


@dataclass(slots=True)
class CommandCall:
    """What a command handler receives."""

    server: Server
    user: User
    message: Message

    @property
    def command(self) -> str:
        return self.message.command

    @property
    def params(self) -> tuple[str, ...]:
        return self.message.params

    def param(self, index: int, default: str = "") -> str:
        return self.message.param(index, default)


type CommandHandler = Callable[[CommandCall], Awaitable[None] | None]


@dataclass(slots=True)
class Command:
    name: str
    handler: CommandHandler
    min_params: int = 0
    phases: frozenset[Phase] = ACTIVE
    oper_only: bool = False
    help: str = ""
    owner: str | None = None  # id of the plugin that registered it


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def __contains__(self, name: str) -> bool:
        return name.upper() in self._commands

    def __iter__(self):
        return iter(self._commands.values())

    def get(self, name: str) -> Command | None:
        return self._commands.get(name.upper())

    def add(self, command: Command, *, override: bool = False) -> None:
        name = command.name.upper()
        if name in self._commands and not override:
            raise ValueError(f"Command {name} already exists")
        command.name = name
        self._commands[name] = command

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
        owner: str | None = ...,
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
        owner: str | None = ...,
        override: bool = ...,
    ) -> Callable[[CommandHandler], CommandHandler]: ...

    def command(
        self,
        name: str,
        handler: CommandHandler | None = None,
        *,
        min_params: int = 0,
        phases: frozenset[Phase] = ACTIVE,
        oper_only: bool = False,
        help: str = "",
        owner: str | None = None,
        override: bool = False,
    ) -> CommandHandler | Callable[[CommandHandler], CommandHandler]:
        """Register a handler, directly or as ``@registry.command("NAME", min_params=1)``."""

        def register(func: CommandHandler) -> CommandHandler:
            self.add(Command(name, func, min_params, phases, oper_only, help, owner), override=override)
            return func

        return register(handler) if handler is not None else register

    def remove(self, name: str) -> None:
        self._commands.pop(name.upper(), None)

    def remove_owner(self, owner: str) -> None:
        for name in [n for n, c in self._commands.items() if c.owner == owner]:
            del self._commands[name]

    def copy(self) -> CommandRegistry:
        clone = CommandRegistry()
        clone._commands = {name: replace(c) for name, c in self._commands.items()}
        return clone


# The commands built into the server, registered by the modules of this package
builtin = CommandRegistry()
