"""PRIVMSG, NOTICE, TAGMSG, AWAY and SETNAME."""

from __future__ import annotations

from ellinetircd.commands.registry import ACTIVE, REGISTERED, CommandCall, builtin
from ellinetircd.constants import IDENTIFY_HELP, MAX_TARGETS, NICKSERV
from ellinetircd.errors import IRCError, no_such_channel, no_such_nick
from ellinetircd.events import MessageSending
from ellinetircd.protocol.message import Message
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, is_channel
from ellinetircd.user import Phase, User


def _client_tags(call: CommandCall) -> dict[str, str | None]:
    """The tags a client may attach to its messages are the ones starting with ``+``."""
    tags = {key: value for key, value in call.message.tags.items() if key.startswith("+")}
    if call.user.account:
        tags["account"] = call.user.account
    return tags


async def _route(call: CommandCall, kind: str) -> None:
    user = call.user
    if not call.params:
        raise IRCError(Numeric.ERR_NORECIPIENT, text=f"No recipient given ({kind})")
    text = None
    if kind != "TAGMSG":
        text = call.param(1)
        if not text:
            raise IRCError(Numeric.ERR_NOTEXTTOSEND, text="No text to send")
    elif "message-tags" not in user.caps:
        raise IRCError(Numeric.ERR_UNKNOWNCOMMAND, "TAGMSG", text="Unknown command")

    targets = list(dict.fromkeys(call.param(0).split(",")))
    if len(targets) > MAX_TARGETS:
        raise IRCError(Numeric.ERR_TOOMANYTARGETS, targets[MAX_TARGETS], text="Too many targets")

    tags = _client_tags(call)
    for target in targets:
        try:
            await _route_one(call, kind, target, text, tags)
        except IRCError as exc:
            if kind == "PRIVMSG":  # no error replies to NOTICEs, so no loops with bots
                user.reply(exc)


async def _route_one(call: CommandCall, kind: str, target: str, text: str | None, tags: dict[str, str | None]) -> None:
    user, server = call.user, call.server
    status = ""
    name = target
    if len(target) > 1 and target[0] in "@+" and is_channel(target[1:]):
        status, name = target[0], target[1:]

    if user.phase is Phase.UNIDENTIFIED and fold(name) != fold(NICKSERV):
        raise IRCError(
            Numeric.ERR_NOTREGISTERED,
            text=f"You must sign in first, only {NICKSERV} can be messaged: {IDENTIFY_HELP}",
        )

    if text is not None:
        event = await server.events.emit(MessageSending(user, name, text, kind))
        if event.cancelled:
            if kind == "PRIVMSG":
                raise IRCError(Numeric.ERR_CANNOTSENDTOCHAN, name, text=event.cancel_reason or "Message blocked")
            return
        text = event.text

    params = (target,) if text is None else (target, text)
    message = Message(kind, params, user.source, tags)

    if is_channel(name):
        channel = server.find_channel(name)
        if channel is None:
            raise no_such_channel(name)
        if not channel.can_speak(user):
            raise IRCError(Numeric.ERR_CANNOTSENDTOCHAN, name, text="Cannot send to channel")
        for member, membership in list(channel.members.items()):
            if member is user:
                continue
            if status == "@" and not membership.op:
                continue
            if status == "+" and not (membership.op or membership.voice):
                continue
            if text is None and "message-tags" not in member.caps:
                continue
            member.send(message)
    else:
        recipient: User | None = server.find_user(name)
        if recipient is None:
            raise no_such_nick(name)
        if text is not None or "message-tags" in recipient.caps:
            recipient.send(message)
        if recipient.away is not None and kind == "PRIVMSG":
            user.numeric(Numeric.RPL_AWAY, recipient.target, text=recipient.away)

    if "echo-message" in user.caps:
        user.send(message)


@builtin.command("PRIVMSG", phases=REGISTERED, help="PRIVMSG <target>{,<target>} <text>")
async def privmsg(call: CommandCall) -> None:
    await _route(call, "PRIVMSG")


@builtin.command("NOTICE", phases=ACTIVE, help="NOTICE <target>{,<target>} <text>")
async def notice(call: CommandCall) -> None:
    await _route(call, "NOTICE")


@builtin.command("TAGMSG", phases=ACTIVE, help="TAGMSG <target>{,<target>}")
async def tagmsg(call: CommandCall) -> None:
    await _route(call, "TAGMSG")


@builtin.command("AWAY", phases=ACTIVE, help="AWAY [<message>]")
def away(call: CommandCall) -> None:
    user = call.user
    text = call.param(0)[: call.server.config.away_length]
    user.away = text or None
    if user.away is None:
        user.numeric(Numeric.RPL_UNAWAY, text="You are no longer marked as being away")
    else:
        user.numeric(Numeric.RPL_NOWAWAY, text="You have been marked as being away")
    notification = Message("AWAY", (user.away,) if user.away else (), user.source)
    for peer in user.peers():
        if "away-notify" in peer.caps:
            peer.send(notification)


@builtin.command("SETNAME", min_params=1, phases=ACTIVE, help="SETNAME <realname>")
def setname(call: CommandCall) -> None:
    user = call.user
    if "setname" not in user.caps:
        raise IRCError(Numeric.ERR_UNKNOWNCOMMAND, "SETNAME", text="Unknown command")
    user.realname = call.param(0)[:150]
    message = Message("SETNAME", (user.realname,), user.source)
    user.send(message)
    for peer in user.peers():
        if "setname" in peer.caps:
            peer.send(message)
