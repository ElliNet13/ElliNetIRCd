"""Users: people connected through a socket, and bots living inside the server."""

from __future__ import annotations

import enum
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import TracebackType
from typing import TYPE_CHECKING, Self

from ellinetircd.errors import IRCError
from ellinetircd.link import Link, LocalLink
from ellinetircd.protocol.message import Message
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, is_channel

if TYPE_CHECKING:
    from ellinetircd.channel import Channel
    from ellinetircd.server import Server

logger = logging.getLogger(__name__)


def _word(text: str) -> str:
    """The first word of ``text``, usable as a middle parameter."""
    word = text.split(" ", 1)[0].lstrip(":")
    return word or "*"


class Phase(enum.Enum):
    REGISTERING = "registering"  # connected, has not finished NICK / USER / CAP / PASS yet
    UNIDENTIFIED = "unidentified"  # registered with a nick that belongs to an account they did not sign in to
    ACTIVE = "active"  # a normal user
    QUIT = "quit"


@dataclass(slots=True)
class SaslState:
    mechanism: str
    data: str = ""


class User:
    def __init__(self, server: Server, link: Link) -> None:
        self.server = server
        self.link = link
        self.nick: str | None = None
        self.ident = "~user"
        self.realname = ""
        self.phase = Phase.REGISTERING
        self.caps: set[str] = set()
        self.modes: set[str] = set()
        self.channels: set[Channel] = set()
        self.account: str | None = None
        self.away: str | None = None
        self.closing = False
        self.quit_reason: str | None = None
        self.connected_at = time.time()
        self.last_active = time.monotonic()  # time.monotonic() of the last line received
        self.is_bot = False
        self.config_oper = False  # the o mode comes from the opers file, not from another operator

        # Registration progress
        self.has_user = False
        self.cap_negotiating = False
        self.cap_version = 301
        self.password_ok = server.config.password is None
        self.sasl: SaslState | None = None

    def __str__(self) -> str:
        return self.nick or f"{self.link.peer_ip}:{self.link.peer_port}"

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self} {self.phase.value}>"

    # -- identity --------------------------------------------------------------------------------

    @property
    def host(self) -> str:
        return self.link.peer_ip

    @property
    def source(self) -> str:
        """``nick!user@host``, the prefix of the messages this user sends."""
        return f"{self.nick or '*'}!{self.ident}@{self.host}"

    @property
    def target(self) -> str:
        """What the server puts as the target of a reply: the nick, or ``*`` before there is one."""
        return self.nick or "*"

    @property
    def registered(self) -> bool:
        return self.phase in (Phase.UNIDENTIFIED, Phase.ACTIVE)

    @property
    def is_oper(self) -> bool:
        return "o" in self.modes

    @property
    def identified(self) -> bool:
        """Whether the user is signed in to the account named like their nick."""
        return self.nick is not None and self.account is not None and fold(self.account) == fold(self.nick)

    # -- sending ---------------------------------------------------------------------------------

    def _prepare(self, message: Message) -> Message:
        """Keep the tags this user asked for, add ``time`` if they want it."""
        wants_time = "server-time" in self.caps
        if not message.tags and not wants_time:
            return message
        tags: dict[str, str | None] = {}
        for key, value in message.tags.items():
            if key == "time":
                needed = "server-time"
            elif key == "account":
                needed = "account-tag"
            else:
                needed = "message-tags"
            if needed in self.caps:
                tags[key] = value
        if wants_time and "time" not in tags:
            tags["time"] = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return Message(message.command, message.params, message.source, tags)

    def send(self, message: Message) -> None:
        """Queue a message for the user. Never blocks, can be called from anywhere."""
        if self.phase is Phase.QUIT:
            return
        self.link.send(self._prepare(message))

    def send_from_server(self, command: str, *params: str) -> None:
        self.send(Message(command, params, self.server.name))

    def numeric(self, numeric: Numeric, *params: str, text: str | None = None) -> None:
        """Send a numeric reply: ``:server NNN <nick> <params...> :<text>``."""
        # Parameters are often what the user typed: only the last one may hold spaces
        args = [self.target, *(_word(param) for param in params)]
        if text is not None:
            args.append(text)
        self.send(Message(f"{numeric:03d}", tuple(args), self.server.name))

    def reply(self, error: IRCError) -> None:
        """Answer with an error raised by a handler."""
        self.numeric(error.numeric, *error.params, text=error.text)

    def notice(self, text: str) -> None:
        """A NOTICE from the server, the way to tell a user something in plain words."""
        self.send(Message("NOTICE", (self.target, text), self.server.name))

    def fail(self, command: str, code: str, text: str) -> None:
        """An IRCv3 standard reply."""
        self.send(Message("FAIL", (command, code, text), self.server.name))

    def disconnect(self, reason: str, *, flush: bool = True) -> None:
        """Close the connection. The other users are told when the connection task cleans up."""
        if self.closing:
            return
        self.closing = True
        self.quit_reason = self.quit_reason or reason
        self.send(Message("ERROR", (f"Closing Link: {self.host} ({reason})",)))
        if flush:
            self.link.close_soon()
        else:
            self.link.abort()

    # -- relations -------------------------------------------------------------------------------

    def peers(self) -> set[User]:
        """Everybody sharing a channel with this user (not the user)."""
        found: set[User] = set()
        for channel in self.channels:
            found.update(channel.members)
        found.discard(self)
        return found

    def share_channel_with(self, other: User) -> bool:
        return any(other in channel.members for channel in self.channels)


@dataclass(slots=True)
class BotMessage:
    """A PRIVMSG or NOTICE a bot received."""

    sender: User | None
    source: str
    target: str
    text: str
    kind: str
    tags: dict[str, str | None] = field(default_factory=dict)

    @property
    def is_private(self) -> bool:
        return not is_channel(self.target)


class Bot(User):
    """
    A user that lives inside the server: it has no socket, so it is never disconnected for
    being idle or flooding, and it is not asked to sign in. Create one with
    ``PluginContext.create_bot(nick)`` and use it as an async context manager::

        async with context.create_bot("Greeter") as bot:
            await bot.join("#lobby")
            async for message in bot.messages():
                await bot.privmsg(message.target, "hello")
    """

    def __init__(self, server: Server, nick: str, realname: str = "ElliNetIRCd bot") -> None:
        super().__init__(server, LocalLink())
        self._requested_nick = nick
        self.realname = realname
        self.ident = "bot"
        self.is_bot = True
        self.modes.update({"B", "o"})  # services need to be able to moderate everywhere

    @property
    def inbox(self) -> LocalLink:
        assert isinstance(self.link, LocalLink)
        return self.link

    async def __aenter__(self) -> Self:
        await self.server.register_bot(self, self._requested_nick)
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.quit("Bot stopped")

    # -- doing things ----------------------------------------------------------------------------

    async def command(self, command: str, *params: str) -> None:
        """Do what a client would do by sending this line."""
        await self.server.dispatch(self, Message(command, params))

    async def join(self, channel: str, key: str | None = None) -> None:
        await self.command("JOIN", channel, *([key] if key else []))

    async def part(self, channel: str, reason: str | None = None) -> None:
        await self.command("PART", channel, *([reason] if reason else []))

    async def privmsg(self, target: str | User, text: str) -> None:
        await self.command("PRIVMSG", str(target), text)

    async def send_notice(self, target: str | User, text: str) -> None:
        await self.command("NOTICE", str(target), text)

    async def quit(self, reason: str = "Bot stopped") -> None:
        if self.phase is not Phase.QUIT:
            self.quit_reason = reason
            await self.server.remove_user(self, reason)
            self.link.close_soon()

    # -- listening -------------------------------------------------------------------------------

    async def incoming(self) -> AsyncIterator[Message]:
        """Every message the server sends this bot, as a client would receive it."""
        async for message in self.inbox.inbox:
            yield message

    async def messages(self) -> AsyncIterator[BotMessage]:
        """The PRIVMSGs and NOTICEs sent to the bot or to a channel it is in."""
        async for message in self.incoming():
            if message.command not in ("PRIVMSG", "NOTICE") or len(message.params) < 2 or not message.source:
                continue
            nick = message.source.partition("!")[0]
            yield BotMessage(
                sender=self.server.find_user(nick),
                source=message.source,
                target=message.params[0],
                text=message.params[1],
                kind=message.command,
                tags=message.tags,
            )
