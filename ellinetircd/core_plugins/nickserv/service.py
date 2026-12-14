"""NickServ: accounts for nicknames. REGISTER, IDENTIFY and GHOST."""

from __future__ import annotations

import logging
import shlex
from datetime import UTC, datetime

import trio

import ellinetircd
from ellinetircd.accounts import AccountExistsError, password_problem
from ellinetircd.constants import IDENTIFY_HELP, NICKSERV
from ellinetircd.plugins import PluginContext, PluginType
from ellinetircd.user import Bot, BotMessage, User

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "NickServ"
PLUGIN_ID = "NickServ"

HELP = [
    "Available commands:",
    f"/msg {NICKSERV} REGISTER <password> [email] - Create an account for your nickname",
    f"/msg {NICKSERV} IDENTIFY <password> - Sign in to your account",
    f"/msg {NICKSERV} LOGOUT - Sign out of your account",
    f"/msg {NICKSERV} GHOST <nickname> <password> - Disconnect someone using your nickname",
    f"/msg {NICKSERV} PASSWD <old password> <new password> - Change your password",
    f"/msg {NICKSERV} SET EMAIL <address|NONE> - Change the email stored with your account",
    f"/msg {NICKSERV} INFO [nickname] - Show information about an account",
    f"/msg {NICKSERV} DROP <password> - Delete your account for good",
]


async def register(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if not 2 <= len(args) <= 3:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} REGISTER <password> [email]")
        await bot.send_notice(user, "Email is optional and does not do anything currently other than be stored.")
        return
    nick = user.nick
    if nick is None:
        return
    problem = password_problem(args[1])
    if problem is not None:
        await bot.send_notice(user, problem)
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


async def logout(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if user.account is None:
        await bot.send_notice(user, "You are not signed in.")
        return
    await context.server.logout(user)
    await bot.send_notice(user, "You have been signed out.")


async def passwd(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if len(args) != 3:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} PASSWD <old password> <new password>")
        return
    account = user.account
    if account is None:
        await bot.send_notice(user, f"You must sign in first: {IDENTIFY_HELP}")
        return
    problem = password_problem(args[2])
    if problem is not None:
        await bot.send_notice(user, problem)
        return
    if args[1] == args[2]:
        await bot.send_notice(user, "The new password must be different from the old one.")
        return
    result = await context.server.check_credentials(user, account, args[1])
    if result.account is None:
        await bot.send_notice(user, _failure_text(result.failure, result.retry_after, "Your account no longer exists."))
        return
    if await context.server.accounts.set_password(result.account, args[2]):
        logger.info("%s changed the password of %s", user, result.account)
        await bot.send_notice(user, "Your password has been changed.")
    else:
        await bot.send_notice(user, "Your account no longer exists.")


async def drop(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if len(args) != 2:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} DROP <password>")
        await bot.send_notice(user, "This deletes your account for good. Your nickname becomes free to register again.")
        return
    account = user.account
    if account is None:
        await bot.send_notice(user, f"You must sign in first: {IDENTIFY_HELP}")
        return
    result = await context.server.check_credentials(user, account, args[1])
    if result.account is None:
        await bot.send_notice(user, _failure_text(result.failure, result.retry_after, "Your account no longer exists."))
        return
    logger.log(ellinetircd.SECURITY, "%s deleted the account %s", user, result.account)
    await context.server.drop_account(result.account)
    await bot.send_notice(user, f"The account {result.account} has been deleted.")


async def set_option(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    if len(args) != 3 or args[1].upper() != "EMAIL":
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} SET EMAIL <address|NONE>")
        return
    account = user.account
    if account is None:
        await bot.send_notice(user, f"You must sign in first: {IDENTIFY_HELP}")
        return
    email: str | None = None if args[2].upper() == "NONE" else args[2]
    if email is not None and not _plausible_email(email):
        await bot.send_notice(user, "That does not look like an email address.")
        return
    await context.server.accounts.set_email(account, email)
    await bot.send_notice(user, "Your email has been removed." if email is None else f"Your email is now {email}.")


def _plausible_email(email: str) -> bool:
    local, _, domain = email.partition("@")
    return bool(local) and "." in domain and len(email) <= 254 and not domain.startswith(".")


async def info(context: PluginContext, bot: Bot, user: User, args: list[str]) -> None:
    server = context.server
    name = args[1] if len(args) > 1 else user.nick
    if name is None or len(args) > 2:
        await bot.send_notice(user, f"Usage: /msg {NICKSERV} INFO [nickname]")
        return
    account = await server.accounts.info(name)
    if account is None:
        await bot.send_notice(user, f"{name} is not a registered nickname.")
        return
    await bot.send_notice(user, f"Account: {account.name}")
    registered = datetime.fromtimestamp(account.registered_at, UTC)
    await bot.send_notice(user, f"Registered: {registered:%Y-%m-%d %H:%M} UTC")
    holder = server.find_user(account.name)
    await bot.send_notice(user, f"Signed in right now: {'yes' if holder is not None and holder.identified else 'no'}")
    own = user.account is not None and user.account.casefold() == account.name.casefold()
    if own or user.is_oper:
        await bot.send_notice(user, f"Email: {account.email or 'none'}")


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
        case "LOGOUT":
            await logout(context, bot, user, args)
        case "PASSWD" | "CHANGEPASS":
            await passwd(context, bot, user, args)
        case "DROP":
            await drop(context, bot, user, args)
        case "SET":
            await set_option(context, bot, user, args)
        case "INFO":
            await info(context, bot, user, args)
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
