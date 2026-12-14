"""NickServ: accounts for nicknames. REGISTER, IDENTIFY and GHOST."""

from __future__ import annotations

import logging
import shlex

import trio

from ellinetircd.accounts import AccountExistsError
from ellinetircd.constants import NICKSERV
from ellinetircd.plugins import PluginContext, PluginType
from ellinetircd.user import Bot, BotMessage, User

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "NickServ"
PLUGIN_ID = "NickServ"

HELP = [
    "Available commands:",
    f"/msg {NICKSERV} REGISTER <password> [email]",
    f"/msg {NICKSERV} IDENTIFY <password>",
    f"/msg {NICKSERV} GHOST <nickname> <password>",
]


async def register(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if not 2 <= len(args) <= 3:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} REGISTER <password> [email]")
        await bot.send_notice(user, "Email is optional and does not do anything currently other than be stored.")
        return
    nick = user.nick
    if nick is None:
        return
    server = context.server
    try:
        account = await server.accounts.register(nick, args[1], args[2] if len(args) > 2 else None)
    except AccountExistsError:
        await bot.send_notice(user, f"This nickname is already registered. Use /msg {NICKSERV} IDENTIFY to sign in.")
        return
    if user.nick == nick:  # still the same one after the (slow) hashing
        await server.identify(user, account)
    await bot.send_notice(user, "Registration successful.")


async def identify(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if len(args) != 2:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} IDENTIFY <password>")
        return
    nick = user.nick
    if nick is None:
        return
    result = await context.server.check_credentials(user, nick, args[1])
    if result.account is None:
        await bot.send_notice(
            user,
            _failure_text(
                result.failure,
                result.retry_after,
                f"You do not have an account. Use /msg {NICKSERV} REGISTER to create one.",
            ),
        )
        return
    if user.nick != nick:  # changed nick while the password was being checked
        return
    await context.server.identify(user, result.account)
    await bot.send_notice(user, "Login successful.")


async def ghost(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    """Disconnect whoever is using a nickname of yours, so you can take it back."""
    if len(args) != 3:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} GHOST <nickname> <password>")
        return
    server = context.server
    ghost_nick, password = args[1], args[2]
    result = await server.check_credentials(user, ghost_nick, password)
    if result.account is None:
        await bot.send_notice(
            user, _failure_text(result.failure, result.retry_after, f"{ghost_nick} is not a registered nickname.")
        )
        return

    target = server.find_user(ghost_nick)
    if target is None:
        await bot.send_notice(user, f"{ghost_nick} is not online.")
    elif target is user:
        await bot.send_notice(user, "You can't ghost yourself.")
    elif target.is_bot:
        await bot.send_notice(user, "Bots can't be ghosted.")
    else:
        logger.info("%s ghosted %s", user, target)
        await server.kill(target, f"GHOST command used by {user.nick}")
        await bot.send_notice(user, f"{ghost_nick} has been ghosted, you can use that nickname now.")


def _failure_text(failure: str | None, retry_after: float, no_account: str) -> str:
    if failure == "locked":
        return f"Too many wrong passwords, try again in {int(retry_after)} seconds."
    if failure == "no_account":
        return no_account
    return "Incorrect password."


async def handle(context: PluginContext, bot: Bot, message: BotMessage) -> None:
    user = message.sender
    if user is None or user.nick is None or user.is_bot:  # bots do not need accounts
        return
    try:
        args = shlex.split(message.text)
    except ValueError:  # unbalanced quotes
        await bot.send_notice(user, "Could not understand that, check your quotes.")
        return
    if not args:
        return

    match args[0].upper():
        case "HELP":
            for line in HELP:
                await bot.send_notice(user, line)
        case "REGISTER":
            await register(context, bot, user, args)
        case "IDENTIFY" | "LOGIN":
            await identify(context, bot, user, args)
        case "GHOST":
            await ghost(context, bot, user, args)
        case _:
            await bot.send_notice(user, f"Unknown command: {args[0]}")


async def setup(context: PluginContext) -> None:
    async with context.create_bot(NICKSERV, "Nickname services") as bot:
        context.ready()
        async with trio.open_nursery() as nursery:
            async for message in bot.messages():
                if message.kind != "PRIVMSG" or not message.is_private:
                    continue
                nursery.start_soon(_guarded, context, bot, message)


async def _guarded(context: PluginContext, bot: Bot, message: BotMessage) -> None:
    # Hashing is slow on purpose, so every message gets a task: one user waiting does not hold up the others
    try:
        await handle(context, bot, message)
    except Exception:
        logger.exception("NickServ failed to handle a message of %s", message.sender)
