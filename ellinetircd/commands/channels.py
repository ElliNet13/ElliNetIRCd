"""Channel commands: JOIN, PART, TOPIC, NAMES, LIST, INVITE, KICK."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ellinetircd.channel import Channel, Membership, Topic
from ellinetircd.commands.registry import CommandCall, builtin
from ellinetircd.errors import IRCError, chanop_needed, no_such_channel, no_such_nick, not_on_channel
from ellinetircd.events import (
    ChannelCreated,
    TopicChanged,
    UserJoined,
    UserJoining,
    UserKicked,
    UserParted,
)
from ellinetircd.protocol.message import Message, chunk_words
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, valid_channel
from ellinetircd.user import User

if TYPE_CHECKING:
    from ellinetircd.server import Server

MAX_NAMES = 10


def send_topic(user: User, channel: Channel) -> None:
    if channel.topic is None:
        user.numeric(Numeric.RPL_NOTOPIC, channel.name, text="No topic is set")
        return
    user.numeric(Numeric.RPL_TOPIC, channel.name, text=channel.topic.text)
    user.numeric(Numeric.RPL_TOPICWHOTIME, channel.name, channel.topic.setter, str(channel.topic.set_at))


def send_names(user: User, channel: Channel) -> None:
    server = user.server
    symbol = "@" if "s" in channel.flags else "="
    multi = "multi-prefix" in user.caps
    with_hostmask = "userhost-in-names" in user.caps
    entries = [
        membership.prefixes(multi) + (member.source if with_hostmask else member.target)
        for member, membership in sorted(channel.members.items(), key=lambda item: fold(item[0].target))
    ]
    overhead = len(f":{server.name} 353 {user.target} {symbol} {channel.name} :") + 2
    for line in chunk_words(entries, 510 - overhead):
        user.numeric(Numeric.RPL_NAMREPLY, symbol, channel.name, text=line)
    user.numeric(Numeric.RPL_ENDOFNAMES, channel.name, text="End of /NAMES list.")


def _join_blocker(server: Server, user: User, channel: Channel | None, key: str | None) -> IRCError | None:
    """Why the user cannot join, or None. Bans, invites, keys and limits."""
    if len(user.channels) >= server.config.max_channels and not user.is_bot:
        return IRCError(Numeric.ERR_TOOMANYCHANNELS, text="You have joined too many channels")
    if channel is None:
        return None
    name = channel.name
    if user in channel.invited:
        return None
    if channel.is_banned(user):
        return IRCError(Numeric.ERR_BANNEDFROMCHAN, name, text="Cannot join channel (+b)")
    if "i" in channel.flags:
        return IRCError(Numeric.ERR_INVITEONLYCHAN, name, text="Cannot join channel (+i)")
    if channel.key is not None and key != channel.key:
        return IRCError(Numeric.ERR_BADCHANNELKEY, name, text="Cannot join channel (+k)")
    if channel.limit is not None and len(channel.members) >= channel.limit:
        return IRCError(Numeric.ERR_CHANNELISFULL, name, text="Cannot join channel (+l)")
    return None


async def _join_one(server: Server, user: User, name: str, key: str | None) -> None:
    if not valid_channel(name):
        raise no_such_channel(name)
    channel = server.find_channel(name)
    if channel is not None and user in channel.members:
        return
    blocker = _join_blocker(server, user, channel, key)
    if blocker is not None:
        if blocker.numeric is Numeric.ERR_TOOMANYCHANNELS:
            blocker.params = (name,)
        raise blocker

    # Plugins get a say once the built-in checks passed, and the world may change while they think
    event = await server.events.emit(UserJoining(user, channel or Channel(name)))
    if event.cancelled:
        raise IRCError(Numeric.ERR_UNKNOWNERROR, "JOIN", text=event.cancel_reason or "Cannot join channel")
    channel = server.find_channel(name)
    if channel is not None and user in channel.members:
        return
    blocker = _join_blocker(server, user, channel, key)
    if blocker is not None:
        raise blocker

    created = channel is None
    if channel is None:
        channel = Channel(name)
        server.channels[fold(name)] = channel
    channel.members[user] = Membership(op=created)  # whoever creates a channel runs it
    channel.invited.discard(user)
    user.channels.add(channel)

    for member in list(channel.members):
        if "extended-join" in member.caps:
            member.send(Message("JOIN", (channel.name, user.account or "*", user.realname), user.source))
        else:
            member.send(Message("JOIN", (channel.name,), user.source))
    if channel.topic is not None:
        send_topic(user, channel)
    send_names(user, channel)
    server.update_status()

    if created:
        await server.events.emit(ChannelCreated(channel))
    await server.events.emit(UserJoined(user, channel))


@builtin.command("JOIN", min_params=1, help="JOIN <channel>{,<channel>} [<key>{,<key>}]")
async def join(call: CommandCall) -> None:
    user, server = call.user, call.server
    if call.param(0) == "0":  # leave everything
        for channel in list(user.channels):
            await _part_one(server, user, channel.name, None)
        return
    names = call.param(0).split(",")
    keys = call.param(1).split(",") if call.param(1) else []
    for index, name in enumerate(names):
        try:
            await _join_one(server, user, name, keys[index] if index < len(keys) else None)
        except IRCError as exc:
            user.reply(exc)


async def _part_one(server: Server, user: User, name: str, reason: str | None) -> None:
    channel = server.find_channel(name)
    if channel is None:
        raise no_such_channel(name)
    if user not in channel.members:
        raise not_on_channel(channel.name)
    params = (channel.name, reason) if reason else (channel.name,)
    channel.broadcast(Message("PART", params, user.source))
    await server.leave_channel(user, channel)
    await server.events.emit(UserParted(user, channel, reason))


@builtin.command("PART", min_params=1, help="PART <channel>{,<channel>} [<reason>]")
async def part(call: CommandCall) -> None:
    reason = call.param(1)[: call.server.config.kick_length] or None
    for name in call.param(0).split(","):
        try:
            await _part_one(call.server, call.user, name, reason)
        except IRCError as exc:
            call.user.reply(exc)


@builtin.command("TOPIC", min_params=1, help="TOPIC <channel> [<topic>]")
async def topic(call: CommandCall) -> None:
    user, server = call.user, call.server
    channel = server.find_channel(call.param(0))
    if channel is None or not channel.visible_to(user):
        raise no_such_channel(call.param(0))

    if len(call.params) < 2:
        send_topic(user, channel)
        return

    if user not in channel.members:
        raise not_on_channel(channel.name)
    if "t" in channel.flags and not channel.can_moderate(user):
        raise chanop_needed(channel.name)
    text = call.param(1)[: server.config.topic_length]
    channel.topic = Topic(text, user.source) if text else None
    channel.broadcast(Message("TOPIC", (channel.name, text), user.source))
    await server.events.emit(TopicChanged(channel, user))


@builtin.command("NAMES", help="NAMES [<channel>{,<channel>}]")
def names(call: CommandCall) -> None:
    user, server = call.user, call.server
    if not call.params:
        for channel in list(server.channels.values()):
            if channel.visible_to(user):
                send_names(user, channel)
        user.numeric(Numeric.RPL_ENDOFNAMES, "*", text="End of /NAMES list.")
        return
    for name in call.param(0).split(",")[:MAX_NAMES]:
        channel = server.find_channel(name)
        if channel is not None and channel.visible_to(user):
            send_names(user, channel)
        else:
            user.numeric(Numeric.RPL_ENDOFNAMES, name, text="End of /NAMES list.")


@builtin.command("LIST", help="LIST [<channel>{,<channel>}] [>n] [<n]")
def list_channels(call: CommandCall) -> None:
    user, server = call.user, call.server
    wanted: set[str] | None = None
    minimum = maximum = None
    for param in call.params:
        for item in param.split(","):
            if item.startswith(">") and item[1:].isdigit():
                minimum = int(item[1:])
            elif item.startswith("<") and item[1:].isdigit():
                maximum = int(item[1:])
            elif item:
                wanted = (wanted or set()) | {fold(item)}

    user.numeric(Numeric.RPL_LISTSTART, "Channel", text="Users  Name")
    for channel in list(server.channels.values()):
        if not channel.visible_to(user):
            continue
        if wanted is not None and fold(channel.name) not in wanted:
            continue
        count = len(channel.members)
        if (minimum is not None and count <= minimum) or (maximum is not None and count >= maximum):
            continue
        user.numeric(Numeric.RPL_LIST, channel.name, str(count), text=channel.topic.text if channel.topic else "")
    user.numeric(Numeric.RPL_LISTEND, text="End of /LIST")


@builtin.command("INVITE", min_params=2, help="INVITE <nick> <channel>")
def invite(call: CommandCall) -> None:
    user, server = call.user, call.server
    target = server.find_user(call.param(0))
    if target is None:
        raise no_such_nick(call.param(0))
    channel = server.find_channel(call.param(1))
    if channel is None:
        raise no_such_channel(call.param(1))
    if user not in channel.members:
        raise not_on_channel(channel.name)
    if "i" in channel.flags and not channel.can_moderate(user):
        raise chanop_needed(channel.name)
    if target in channel.members:
        raise IRCError(Numeric.ERR_USERONCHANNEL, target.target, channel.name, text="is already on channel")

    channel.invited.add(target)
    user.numeric(Numeric.RPL_INVITING, target.target, channel.name)
    message = Message("INVITE", (target.target, channel.name), user.source)
    target.send(message)
    for member in list(channel.members):
        if member is not user and "invite-notify" in member.caps and channel.is_op(member):
            member.send(message)
    if target.away is not None:
        user.numeric(Numeric.RPL_AWAY, target.target, text=target.away)


@builtin.command("KICK", min_params=2, help="KICK <channel> <nick>{,<nick>} [<reason>]")
async def kick(call: CommandCall) -> None:
    user, server = call.user, call.server
    channel = server.find_channel(call.param(0))
    if channel is None:
        raise no_such_channel(call.param(0))
    if not channel.can_moderate(user):
        if user not in channel.members:
            raise not_on_channel(channel.name)
        raise chanop_needed(channel.name)

    reason = (call.param(2) or user.target)[: server.config.kick_length]
    for nick in call.param(1).split(","):
        victim = server.find_user(nick)
        if victim is None or victim not in channel.members:
            user.numeric(Numeric.ERR_USERNOTINCHANNEL, nick, channel.name, text="They aren't on that channel")
            continue
        # The victim hears it too, so tell the channel before taking them out
        channel.broadcast(Message("KICK", (channel.name, victim.target, reason), user.source))
        await server.leave_channel(victim, channel)
        await server.events.emit(UserKicked(channel, user, victim, reason))
