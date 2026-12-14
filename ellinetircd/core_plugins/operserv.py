"""OperServ: server administration for IRC operators."""

from __future__ import annotations

import logging
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import ellinetircd
from ellinetircd.accounts import password_problem
from ellinetircd.plugins import PluginContext, PluginType
from ellinetircd.user import Bot, User

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "OperServ"
PLUGIN_ID = "OperServ"

OPERSERV = "OperServ"

type Handler = Callable[[Call], Awaitable[None]]


@dataclass(slots=True)
class Call:
    context: PluginContext
    bot: Bot
    user: User  # the operator
    args: list[str]  # args[0] is the command

    async def say(self, text: str) -> None:
        await self.bot.send_notice(self.user, text)

    def audit(self, text: str) -> None:
        """Operator actions that change things are written to the log at SECURITY level."""
        logger.log(ellinetircd.SECURITY, "%s: %s", self.user, text)


@dataclass(frozen=True, slots=True)
class Command:
    handler: Handler
    usage: str
    summary: str
    min_args: int = 0


COMMANDS: dict[str, Command] = {}


def command(name: str, usage: str, summary: str, min_args: int = 0) -> Callable[[Handler], Handler]:
    def register(handler: Handler) -> Handler:
        COMMANDS[name] = Command(handler, usage, summary, min_args)
        return handler

    return register


@command("HELP", "HELP [command]", "Lists the commands")
async def help_(call: Call) -> None:
    if len(call.args) > 1:
        found = COMMANDS.get(call.args[1].upper())
        if found is None:
            await call.say(f"Unknown command: {call.args[1]}")
        else:
            await call.say(f"Usage: /msg {OPERSERV} {found.usage}")
            await call.say(found.summary)
        return
    await call.say("Available commands:")
    for found in COMMANDS.values():
        await call.say(f"/msg {OPERSERV} {found.usage} - {found.summary}")


@command("STATS", "STATS", "Shows how long the server has been up and how busy it is")
async def stats(call: Call) -> None:
    server = call.context.server
    up = int((datetime.now(UTC) - server.created_at).total_seconds())
    days, rest = divmod(up, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    users = [user for user in server.registered_users if not user.is_bot]
    await call.say(f"{server.name} {ellinetircd.__version__} on {server.network}")
    await call.say(f"Up for {days}d {hours}h {minutes}m")
    await call.say(
        f"Users: {len(users)} ({sum(1 for u in users if u.is_oper)} operators), channels: {len(server.channels)}"
    )
    await call.say(f"Registered accounts: {await server.accounts.count()}")
    running = sum(1 for loaded in server.plugins.loaded.values() if loaded.state == "running")
    await call.say(f"Plugins: {running} running of {len(server.plugins.loaded)}")


@command("INFO", "INFO <nickname>", "Shows who a user is: address, account, modes and channels", min_args=1)
async def info(call: Call) -> None:
    target = call.context.server.find_user(call.args[1])
    if target is None:
        await call.say(f"{call.args[1]} is not online.")
        return
    link = target.link
    await call.say(f"{target.source} ({target.realname})")
    await call.say(f"Address: {link.peer_ip}:{link.peer_port}{' (TLS)' if link.secure else ''}")
    await call.say(f"Account: {target.account or 'none'}")
    await call.say(f"Modes: +{''.join(sorted(target.modes))}")
    await call.say(f"Channels: {' '.join(sorted(c.name for c in target.channels)) or 'none'}")
    if not target.is_bot:
        await call.say(f"Idle: {int(time.monotonic() - target.last_active)} seconds")


@command("CHANNELS", "CHANNELS", "Lists every channel, even secret ones, with its member count")
async def channels(call: Call) -> None:
    found = sorted(call.context.server.channels.values(), key=lambda c: c.name.casefold())
    if not found:
        await call.say("There are no channels.")
    for channel in found:
        await call.say(f"{channel.name}: {len(channel.members)} member(s), modes {channel.mode_string(True)}")


@command("KILL", "KILL <nickname> [reason]", "Disconnects a user", min_args=1)
async def kill(call: Call) -> None:
    server = call.context.server
    target = server.find_user(call.args[1])
    if target is None:
        await call.say(f"{call.args[1]} is not online.")
    elif target is call.user:
        await call.say("You can't kill yourself.")
    elif target.is_bot:
        await call.say("Bots can't be killed, unload their plugin instead.")
    else:
        reason = " ".join(call.args[2:]) or "No reason given"
        call.audit(f"killed {target} ({reason})")
        await server.kill(target, f"Killed by {call.user.nick}: {reason}")
        await call.say(f"{target.nick} has been disconnected.")


@command("GLOBAL", "GLOBAL <message>", "Sends a notice to everybody on the server", min_args=1)
async def global_(call: Call) -> None:
    text = " ".join(call.args[1:])
    call.audit(f"sent a global notice: {text}")
    sent = 0
    for target in call.context.server.registered_users:
        if not target.is_bot:
            await call.bot.send_notice(target, f"[Global notice from {call.user.nick}] {text}")
            sent += 1
    await call.say(f"Sent to {sent} user(s).")


@command("DROP", "DROP <account>", "Deletes an account and signs out whoever uses it", min_args=1)
async def drop(call: Call) -> None:
    name = call.args[1]
    call.audit(f"deleted the account {name}")
    if await call.context.server.drop_account(name):
        await call.say(f"The account {name} has been deleted.")
    else:
        await call.say(f"There is no account named {name}.")


@command("RESETPASS", "RESETPASS <account> <new password>", "Sets a new password on an account", min_args=2)
async def reset_password(call: Call) -> None:
    name, password = call.args[1], call.args[2]
    problem = password_problem(password)
    if problem is not None:
        await call.say(problem)
        return
    call.audit(f"reset the password of {name}")
    if await call.context.server.accounts.set_password(name, password):
        await call.say(f"The password of {name} has been changed.")
    else:
        await call.say(f"There is no account named {name}.")


@command("PLUGINS", "PLUGINS", "Lists the plugins and their state")
async def plugins(call: Call) -> None:
    for loaded in call.context.server.plugins.loaded.values():
        detail = f" ({loaded.error})" if loaded.error else ""
        await call.say(f"{loaded.plugin.id} {loaded.plugin.version}: {loaded.state}{detail}")


@command("UNLOAD", "UNLOAD <plugin id>", "Stops a plugin and takes back what it added", min_args=1)
async def unload(call: Call) -> None:
    plugin_id = call.args[1]
    if plugin_id.casefold() == PLUGIN_ID.casefold():
        await call.say("OperServ can't unload itself.")
        return
    matches = [key for key in call.context.server.plugins.loaded if key.casefold() == plugin_id.casefold()]
    if not matches:
        await call.say(f"There is no plugin with the id {plugin_id}.")
        return
    call.audit(f"unloaded the plugin {matches[0]}")
    await call.context.server.plugins.unload(matches[0])
    await call.say(f"{matches[0]} has been unloaded.")


@command("REHASH", "REHASH", "Reads the opers and MOTD files again")
async def rehash(call: Call) -> None:
    call.audit("rehashed the server")
    await call.context.server.rehash()
    await call.say("Done.")


@command("SHUTDOWN", "SHUTDOWN [reason]", "Shuts down the server")
async def shutdown(call: Call) -> None:
    call.audit("shut the server down")
    call.context.server.request_shutdown(" ".join(call.args[1:]) or "Server is shutting down")


async def handle(context: PluginContext, bot: Bot, user: User, text: str) -> None:
    try:
        args = shlex.split(text)
    except ValueError:  # unbalanced quotes
        await bot.send_notice(user, "Could not understand that, check your quotes.")
        return
    if not args:
        return
    found = COMMANDS.get(args[0].upper())
    if found is None:
        await bot.send_notice(user, f"Unknown command: {args[0]}. Try HELP.")
        return
    if len(args) - 1 < found.min_args:
        await bot.send_notice(user, f"Usage: /msg {OPERSERV} {found.usage}")
        return
    await found.handler(Call(context, bot, user, args))


async def setup(context: PluginContext) -> None:
    async with context.create_bot(OPERSERV, "Operator services") as bot:
        context.ready()
        async for message in bot.messages():
            user = message.sender
            if user is None or not message.is_private or message.kind != "PRIVMSG" or user.is_bot:
                continue
            if not user.is_oper:
                await bot.send_notice(user, "You must be an operator to use OperServ.")
                continue
            try:
                await handle(context, bot, user, message.text)
            except Exception:
                logger.exception("OperServ failed to handle a message of %s", user)
                await bot.send_notice(user, "Something went wrong, see the server log.")
