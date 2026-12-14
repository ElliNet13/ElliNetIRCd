"""Asking the server about users and about itself."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import ellinetircd
from ellinetircd.channel import Channel
from ellinetircd.commands.registry import ACTIVE, CommandCall, builtin
from ellinetircd.errors import no_such_nick
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, is_channel, mask_matches
from ellinetircd.user import User


def _visible(viewer: User, user: User) -> bool:
    """Invisible users (+i) only show to people who share a channel with them, and to operators."""
    return "i" not in user.modes or viewer is user or viewer.is_oper or viewer.share_channel_with(user)


def _flags(viewer: User, user: User, channel: Channel | None) -> str:
    flags = "G" if user.away is not None else "H"
    if user.is_oper:
        flags += "*"
    if channel is not None and user in channel.members:
        flags += channel.members[user].prefixes("multi-prefix" in viewer.caps)
    return flags


@builtin.command("WHO", help="WHO [<mask> [o]]")
def who(call: CommandCall) -> None:
    viewer, server = call.user, call.server
    mask = call.param(0) or "*"
    only_opers = "o" in call.param(1)

    channel: Channel | None = None
    if is_channel(mask):
        channel = server.find_channel(mask)
        candidates = list(channel.members) if channel is not None and channel.visible_to(viewer) else []
    elif mask in ("*", "0"):
        candidates = [user for user in server.registered_users if _visible(viewer, user)]
    else:
        candidates = [
            user
            for user in server.registered_users
            if _visible(viewer, user)
            and (
                mask_matches(mask, user.target)
                or mask_matches(mask, f"{user.ident}@{user.host}")
                or mask_matches(mask, user.realname)
            )
        ]

    for user in sorted(candidates, key=lambda u: fold(u.target)):
        if only_opers and not user.is_oper:
            continue
        shown = channel or next(iter(sorted(user.channels, key=lambda c: c.name)), None)
        viewer.numeric(
            Numeric.RPL_WHOREPLY,
            shown.name if shown else "*",
            user.ident,
            user.host,
            server.name,
            user.target,
            _flags(viewer, user, shown),
            text=f"0 {user.realname}",
        )
    viewer.numeric(Numeric.RPL_ENDOFWHO, mask, text="End of /WHO list.")


@builtin.command("WHOIS", min_params=1, help="WHOIS [<server>] <nick>{,<nick>}")
def whois(call: CommandCall) -> None:
    viewer, server = call.user, call.server
    for nick in call.params[-1].split(",")[:4]:
        user = server.find_user(nick)
        if user is None:
            viewer.reply(no_such_nick(nick))
        else:
            viewer.numeric(Numeric.RPL_WHOISUSER, user.target, user.ident, user.host, "*", text=user.realname)
            viewer.numeric(Numeric.RPL_WHOISSERVER, user.target, server.name, text=server.network)
            if user.is_bot:
                viewer.numeric(Numeric.RPL_WHOISBOT, user.target, text=f"is a bot on {server.network}")
            if user.is_oper:
                viewer.numeric(Numeric.RPL_WHOISOPERATOR, user.target, text="is an IRC operator")
            if user.account:
                viewer.numeric(Numeric.RPL_WHOISACCOUNT, user.target, user.account, text="is logged in as")
            if user.away is not None:
                viewer.numeric(Numeric.RPL_AWAY, user.target, text=user.away)
            channels = [
                channel.members[user].prefixes("multi-prefix" in viewer.caps) + channel.name
                for channel in sorted(user.channels, key=lambda c: c.name)
                if channel.visible_to(viewer) or viewer in channel.members
            ]
            if channels:
                viewer.numeric(Numeric.RPL_WHOISCHANNELS, user.target, text=" ".join(channels))
            if user.link.secure:
                viewer.numeric(Numeric.RPL_WHOISSECURE, user.target, text="is using a secure connection")
            idle = int(time.monotonic() - user.last_active) if not user.is_bot else 0
            viewer.numeric(
                Numeric.RPL_WHOISIDLE,
                user.target,
                str(idle),
                str(int(user.connected_at)),
                text="seconds idle, signon time",
            )
        viewer.numeric(Numeric.RPL_ENDOFWHOIS, nick, text="End of /WHOIS list.")


@builtin.command("USERHOST", min_params=1, help="USERHOST <nick>{ <nick>}")
def userhost(call: CommandCall) -> None:
    replies: list[str] = []
    for nick in call.params[:5]:
        user = call.server.find_user(nick)
        if user is not None:
            oper = "*" if user.is_oper else ""
            replies.append(f"{user.target}{oper}={'-' if user.away is not None else '+'}{user.ident}@{user.host}")
    call.user.numeric(Numeric.RPL_USERHOST, text=" ".join(replies))


@builtin.command("ISON", min_params=1, help="ISON <nick>{ <nick>}")
def ison(call: CommandCall) -> None:
    online = [user.target for nick in call.params if (user := call.server.find_user(nick)) is not None]
    call.user.numeric(Numeric.RPL_ISON, text=" ".join(online))


@builtin.command("MOTD", help="MOTD")
def motd(call: CommandCall) -> None:
    call.server.send_motd(call.user)


@builtin.command("LUSERS", help="LUSERS")
def lusers(call: CommandCall) -> None:
    call.server.send_lusers(call.user)


@builtin.command("VERSION", help="VERSION")
def version(call: CommandCall) -> None:
    server, user = call.server, call.user
    user.numeric(Numeric.RPL_VERSION, f"ellinetircd-{ellinetircd.__version__}", server.name, text="")
    tokens = server.isupport_tokens()
    for start in range(0, len(tokens), 13):
        user.numeric(Numeric.RPL_ISUPPORT, *tokens[start : start + 13], text="are supported by this server")


@builtin.command("TIME", help="TIME")
def time_command(call: CommandCall) -> None:
    now = datetime.fromtimestamp(time.time(), UTC)
    call.user.numeric(Numeric.RPL_TIME, call.server.name, text=now.strftime("%A %B %d %Y -- %H:%M:%S +00:00"))


@builtin.command("REHASH", phases=ACTIVE, oper_only=True, help="REHASH")
async def rehash(call: CommandCall) -> None:
    call.user.numeric(Numeric.RPL_REHASHING, "opers and motd", text="Rehashing")
    await call.server.rehash()
