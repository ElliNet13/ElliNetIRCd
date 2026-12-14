"""Console log of what happens on the server: who connects, joins, leaves, signs in, and so on."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ellinetircd.events import (
    ChannelCreated,
    ChannelDestroyed,
    ChannelModeChanged,
    Event,
    Handler,
    NickChanged,
    Rehashed,
    ServerStopping,
    TopicChanged,
    UserIdentified,
    UserJoined,
    UserKicked,
    UserModeChanged,
    UserParted,
    UserQuit,
    UserRegistered,
)

if TYPE_CHECKING:
    from ellinetircd.server import Server

logger = logging.getLogger("ellinetircd.activity")

LOW_PRIORITY = 1000  # after everything else, so the log shows what really happened
OWNER = "activity-log"


def attach(server: Server) -> None:
    """Subscribe the log lines to the server's events. Message contents are never logged."""
    bus = server.events

    def on[E: Event](event_type: type[E], handler: Handler[E]) -> None:
        bus.subscribe(event_type, handler, priority=LOW_PRIORITY, owner=OWNER)

    def registered(event: UserRegistered) -> None:
        user = event.user
        if not user.is_bot:
            logger.info("%s signed on (%s)%s", user.source, user.realname, " over TLS" if user.link.secure else "")

    def quit_(event: UserQuit) -> None:
        if not event.user.is_bot:
            logger.info("%s quit (%s)", event.user.source, event.reason)

    def nick(event: NickChanged) -> None:
        logger.info("%s is now known as %s", event.old_nick, event.user.nick)

    def identified(event: UserIdentified) -> None:
        logger.info("%s signed in to account %s", event.user.source, event.account)

    def user_mode(event: UserModeChanged) -> None:
        if "o" in event.changes:
            logger.info("%s changed their modes: %s", event.user, event.changes)

    def created(event: ChannelCreated) -> None:
        logger.info("Channel %s created", event.channel.name)

    def destroyed(event: ChannelDestroyed) -> None:
        logger.debug("Channel %s is empty and was removed", event.channel.name)

    def joined(event: UserJoined) -> None:
        if not event.user.is_bot:
            logger.info("%s joined %s", event.user, event.channel.name)

    def parted(event: UserParted) -> None:
        if not event.user.is_bot:
            logger.info("%s left %s%s", event.user, event.channel.name, f" ({event.reason})" if event.reason else "")

    def kicked(event: UserKicked) -> None:
        logger.info("%s kicked %s from %s (%s)", event.kicker, event.victim, event.channel.name, event.reason)

    def topic(event: TopicChanged) -> None:
        logger.info("%s changed the topic of %s", event.setter, event.channel.name)

    def channel_mode(event: ChannelModeChanged) -> None:
        logger.info("%s set mode %s on %s", event.setter, event.changes, event.channel.name)

    def rehashed(_event: Rehashed) -> None:
        logger.info("Configuration files were read again")

    def stopping(_event: ServerStopping) -> None:
        logger.info("Shutting down")

    on(UserRegistered, registered)
    on(UserQuit, quit_)
    on(NickChanged, nick)
    on(UserIdentified, identified)
    on(UserModeChanged, user_mode)
    on(ChannelCreated, created)
    on(ChannelDestroyed, destroyed)
    on(UserJoined, joined)
    on(UserParted, parted)
    on(UserKicked, kicked)
    on(TopicChanged, topic)
    on(ChannelModeChanged, channel_mode)
    on(Rehashed, rehashed)
    on(ServerStopping, stopping)
