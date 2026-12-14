"""The MODE command, for users and for channels."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ellinetircd.channel import Ban
from ellinetircd.commands.registry import CommandCall, builtin
from ellinetircd.constants import MAX_MODES
from ellinetircd.errors import IRCError, chanop_needed, no_such_channel, no_such_nick
from ellinetircd.events import ChannelModeChanged, UserModeChanged
from ellinetircd.protocol.message import Message
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, is_channel, normalize_mask
from ellinetircd.user import User

if TYPE_CHECKING:
    from ellinetircd.server import Server


@builtin.command("MODE", min_params=1, help="MODE <target> [<modes> [<parameters>...]]")
async def mode(call: CommandCall) -> None:
    target = call.param(0)
    if is_channel(target):
        await _channel_mode(call, call.server, call.user, target)
    else:
        await _user_mode(call.server, call.user, target, call.param(1))


# -- users ---------------------------------------------------------------------------------------


async def _user_mode(server: Server, user: User, target: str, modes: str) -> None:
    subject = server.find_user(target)
    if subject is None:
        raise no_such_nick(target)
    if subject is not user and not user.is_oper:
        raise IRCError(Numeric.ERR_USERSDONTMATCH, text="Can't change or view the modes of other users")

    if not modes:
        user.numeric(Numeric.RPL_UMODEIS, "+" + "".join(sorted(subject.modes)))
        return

    adding = True
    changes: list[tuple[str, str]] = []
    for char in modes:
        if char in "+-":
            adding = char == "+"
            continue
        if char not in server.user_modes:
            user.numeric(Numeric.ERR_UMODEUNKNOWNFLAG, text="Unknown MODE flag")
            continue
        if char in {"r", "B"}:
            continue  # decided by the server alone
        if char == "o":
            # Only operators grant it, and anybody can give theirs up, but bots keep theirs
            if adding and not user.is_oper:
                continue
            if not adding and subject.is_bot:
                user.notice("Bots cannot be demoted")
                continue
        elif char not in server.self_settable_user_modes and not user.is_oper:
            continue

        if adding and char not in subject.modes:
            subject.modes.add(char)
            changes.append(("+", char))
        elif not adding and char in subject.modes:
            subject.modes.discard(char)
            changes.append(("-", char))

    if changes:
        summary = _summarize([(sign, letter, None) for sign, letter in changes])
        message = Message("MODE", (subject.target, summary[0]), user.source)
        subject.send(message)
        if subject is not user:
            user.send(message)
        await server.events.emit(UserModeChanged(subject, summary[0]))


# -- channels ------------------------------------------------------------------------------------


def _summarize(changes: list[tuple[str, str, str | None]]) -> list[str]:
    """``[("+", "o", "bob"), ("-", "b", "x!*@*")]`` becomes ``["+o-b", "bob", "x!*@*"]``."""
    letters = ""
    last = ""
    arguments: list[str] = []
    for sign, letter, argument in changes:
        if sign != last:
            letters += sign
            last = sign
        letters += letter
        if argument is not None:
            arguments.append(argument)
    return [letters, *arguments]


async def _channel_mode(call: CommandCall, server: Server, user: User, target: str) -> None:
    channel = server.find_channel(target)
    if channel is None or not channel.visible_to(user):
        raise no_such_channel(target)
    modes = call.param(1)

    if not modes:
        user.numeric(Numeric.RPL_CHANNELMODEIS, channel.name, *channel.mode_string(user in channel.members).split(" "))
        user.numeric(Numeric.RPL_CREATIONTIME, channel.name, str(channel.created_at))
        return

    remaining = list(call.params[2:])
    adding = True
    applied: list[tuple[str, str, str | None]] = []
    list_bans = False
    budget = MAX_MODES
    checked = False

    for char in modes:
        if char in "+-":
            adding = char == "+"
            continue
        if char not in "ovbkl" and char not in server.channel_flag_modes:
            user.numeric(Numeric.ERR_UNKNOWNMODE, char, text="is unknown mode char to me")
            continue
        if char == "b" and not remaining:
            list_bans = True  # "MODE #chan b" asks for the ban list
            continue

        if not checked:
            if not channel.can_moderate(user):
                raise chanop_needed(channel.name)
            checked = True

        needs_param = char in "ovbk" or (char == "l" and adding)
        argument = None
        if needs_param:
            if not remaining:
                if char == "k" and not adding:
                    argument = "*"
                else:
                    user.numeric(Numeric.ERR_NEEDMOREPARAMS, "MODE", text="Not enough parameters")
                    continue
            else:
                argument = remaining.pop(0)
            if budget <= 0:
                continue
            budget -= 1

        if char in server.channel_flag_modes:
            if adding and char not in channel.flags:
                channel.flags.add(char)
                applied.append(("+", char, None))
            elif not adding and char in channel.flags:
                channel.flags.discard(char)
                applied.append(("-", char, None))

        elif char in "ov":
            assert argument is not None
            member = server.find_user(argument)
            if member is None:
                user.reply(no_such_nick(argument))
            elif member not in channel.members:
                user.numeric(
                    Numeric.ERR_USERNOTINCHANNEL, member.target, channel.name, text="They aren't on that channel"
                )
            else:
                membership = channel.members[member]
                current = membership.op if char == "o" else membership.voice
                if current != adding:
                    if char == "o":
                        membership.op = adding
                    else:
                        membership.voice = adding
                    applied.append(("+" if adding else "-", char, member.target))

        elif char == "b":
            assert argument is not None
            mask = normalize_mask(argument)
            if adding:
                if fold(mask) in channel.bans:
                    continue
                if len(channel.bans) >= server.config.max_bans:
                    user.numeric(Numeric.ERR_BANLISTFULL, channel.name, mask, text="Channel ban list is full")
                    continue
                channel.bans[fold(mask)] = Ban(mask, user.source)
                applied.append(("+", "b", mask))
            elif channel.bans.pop(fold(mask), None) is not None:
                applied.append(("-", "b", mask))

        elif char == "k":
            assert argument is not None
            if adding:
                if channel.key is not None:
                    user.numeric(Numeric.ERR_KEYSET, channel.name, text="Channel key already set")
                elif argument and not any(c in argument for c in " ,:\0") and len(argument) <= 23:
                    channel.key = argument
                    applied.append(("+", "k", argument))
            elif channel.key is not None:
                applied.append(("-", "k", channel.key))
                channel.key = None

        elif char == "l":
            if adding:
                assert argument is not None
                if argument.isdigit() and 0 < int(argument) < 1_000_000:
                    channel.limit = int(argument)
                    applied.append(("+", "l", str(channel.limit)))
            elif channel.limit is not None:
                channel.limit = None
                applied.append(("-", "l", None))

    if applied:
        summary = _summarize(applied)
        channel.broadcast(Message("MODE", (channel.name, *summary), user.source))
        await server.events.emit(ChannelModeChanged(channel, user, summary[0]))

    if list_bans:
        for ban in channel.bans.values():
            user.numeric(Numeric.RPL_BANLIST, channel.name, ban.mask, ban.setter, str(ban.set_at))
        user.numeric(Numeric.RPL_ENDOFBANLIST, channel.name, text="End of channel ban list")
