"""Events the server emits, which plugins can subscribe to."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ellinetircd.protocol.message import Message

if TYPE_CHECKING:
    from ellinetircd.channel import Channel
    from ellinetircd.user import User

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Event:
    """Base class of every event."""


@dataclass(slots=True)
class CancellableEvent(Event):
    """An event emitted *before* something happens: a handler can stop it with :meth:`cancel`."""

    cancelled: bool = field(default=False, init=False)
    cancel_reason: str = field(default="", init=False)

    def cancel(self, reason: str = "") -> None:
        self.cancelled = True
        self.cancel_reason = reason


# -- server ------------------------------------------------------------------------------------


@dataclass(slots=True)
class ServerStarted(Event):
    pass


@dataclass(slots=True)
class ServerStopping(Event):
    pass


@dataclass(slots=True)
class Rehashed(Event):
    """The operator asked for the configuration files to be read again."""


# -- users -------------------------------------------------------------------------------------


@dataclass(slots=True)
class UserConnected(Event):
    user: User


@dataclass(slots=True)
class UserRegistered(Event):
    """The user finished registering, the welcome messages were sent."""

    user: User


@dataclass(slots=True)
class UserQuit(Event):
    user: User
    reason: str


@dataclass(slots=True)
class NickChanged(Event):
    user: User
    old_nick: str


@dataclass(slots=True)
class UserIdentified(Event):
    """The user signed in to an account (NickServ or SASL)."""

    user: User
    account: str


@dataclass(slots=True)
class UserModeChanged(Event):
    user: User
    changes: str  # e.g. "+o"


@dataclass(slots=True)
class CommandReceived(CancellableEvent):
    """A command arrived and passed the checks, before its handler runs."""

    user: User
    message: Message


@dataclass(slots=True)
class MessageSending(CancellableEvent):
    """A PRIVMSG or NOTICE is about to be delivered. Handlers may rewrite ``text``."""

    sender: User
    target: str
    text: str
    kind: str  # "PRIVMSG" or "NOTICE"


# -- channels ----------------------------------------------------------------------------------


@dataclass(slots=True)
class ChannelCreated(Event):
    channel: Channel


@dataclass(slots=True)
class ChannelDestroyed(Event):
    channel: Channel


@dataclass(slots=True)
class UserJoining(CancellableEvent):
    """A user is about to join (after the built-in checks passed)."""

    user: User
    channel: Channel


@dataclass(slots=True)
class UserJoined(Event):
    user: User
    channel: Channel


@dataclass(slots=True)
class UserParted(Event):
    user: User
    channel: Channel
    reason: str | None


@dataclass(slots=True)
class UserKicked(Event):
    channel: Channel
    kicker: User
    victim: User
    reason: str


@dataclass(slots=True)
class TopicChanged(Event):
    channel: Channel
    setter: User


@dataclass(slots=True)
class ChannelModeChanged(Event):
    channel: Channel
    setter: User
    changes: str  # e.g. "+ob"


EVENT_TYPES: dict[str, type[Event]] = {
    cls.__name__: cls
    for cls in (
        ServerStarted,
        ServerStopping,
        Rehashed,
        UserConnected,
        UserRegistered,
        UserQuit,
        NickChanged,
        UserIdentified,
        UserModeChanged,
        CommandReceived,
        MessageSending,
        ChannelCreated,
        ChannelDestroyed,
        UserJoining,
        UserJoined,
        UserParted,
        UserKicked,
        TopicChanged,
        ChannelModeChanged,
    )
}

type Handler[E: Event] = Callable[[E], Awaitable[None] | None]


@dataclass(slots=True)
class _Subscription:
    event_type: type[Event]
    handler: Callable[[Any], Awaitable[None] | None]
    priority: int
    owner: str | None


class EventBus:
    def __init__(self) -> None:
        self._subscriptions: list[_Subscription] = []

    def subscribe[E: Event](
        self, event_type: type[E], handler: Handler[E], *, priority: int = 0, owner: str | None = None
    ) -> Callable[[], None]:
        """Call ``handler`` for each event of the type (lower priority runs first). Returns an unsubscribe function."""
        subscription = _Subscription(event_type, handler, priority, owner)
        self._subscriptions.append(subscription)
        self._subscriptions.sort(key=lambda s: s.priority)

        def unsubscribe() -> None:
            if subscription in self._subscriptions:
                self._subscriptions.remove(subscription)

        return unsubscribe

    def remove_owner(self, owner: str) -> None:
        self._subscriptions = [s for s in self._subscriptions if s.owner != owner]

    async def emit[E: Event](self, event: E) -> E:
        """
        Run the handlers one after the other. A handler that raises is logged and skipped,
        a cancelled event stops going to the next handlers. Returns the event.
        """
        for subscription in list(self._subscriptions):
            if not isinstance(event, subscription.event_type):
                continue
            try:
                result = subscription.handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("Handler of %s (plugin %s) failed", type(event).__name__, subscription.owner)
            if isinstance(event, CancellableEvent) and event.cancelled:
                break
        return event
