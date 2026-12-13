from ellinetircd.PluginAPI import GenericContext, PluginType
from ellinetircd.accounts import get_connection, add_user, verify_password, UserNotFoundError, UserAlreadyExistsError
from ellinetircd.user import BotUser
from ellinetircd.utils import find_user_from_nick
from typing import Optional
import trio
import logging
import shlex
from pathlib import Path

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "NickServ"
PLUGIN_ID = "NickServ"

DATABASE_PATH = Path("NickServ.db")

async def setup(context: GenericContext):
    conn = get_connection()
    c = conn.cursor()
    async with trio.open_nursery() as nursery:
        async with BotUser(nursery) as bot:
            await bot.register("NickServ")
            async for user, channel, message in bot.messages():
                if channel:
                    continue

                if "B" in user.modes: # Bots can't use NickServ
                    continue

                try:
                    args = shlex.split(message)
                except ValueError: # unbalanced quotes
                    await bot.send_message(user, "Could not understand that, check your quotes.")
                    continue
                if not args:
                    continue

                match args[0].upper():
                    case "HELP":
                        await bot.send_message(user, "Available commands:")
                        await bot.send_message(user, "/msg NickServ REGISTER <password> [email]")
                        await bot.send_message(user, "/msg NickServ IDENTIFY <password>")
                        await bot.send_message(user, "/msg NickServ GHOST <nickname> <password>")

                    case "REGISTER":
                        if user.nick is None:
                            continue
                        if not 2 <= len(args) <= 3:
                            await bot.send_message(user, "Usage: /msg NickServ REGISTER <password> [email]")
                            await bot.send_message(user, "Email is optional and does not do anything currently other then be stored.")
                            continue

                        password = args[1]
                        email: Optional[str] = None
                        if len(args) > 2:
                            email = args[2]

                        try:
                            add_user(c, user.nick, password, email)
                        except UserAlreadyExistsError:
                            await bot.send_message(user, "This nickname is already registered. Use /msg NickServ IDENTIFY to sign in.")
                            continue
                        user.identify()
                        await bot.send_message(user, "Registration successful.")
                    case "IDENTIFY"|"LOGIN":
                        if user.nick is None:
                            continue
                        if len(args) != 2:
                            await bot.send_message(user, "Usage: /msg NickServ IDENTIFY <password>")
                            continue
                        password = args[1]
                        try:
                            if not verify_password(c, user.nick, password):
                                await bot.send_message(user, "Incorrect password.")
                                continue
                        except UserNotFoundError:
                            await bot.send_message(user, "You do not have an account. Use /msg NickServ REGISTER to create one.")
                            continue
                        is_oper = user.identify()
                        await bot.send_message(user, "Login successful.")
                        if is_oper:
                            await bot.send_message(user, "+o has been granted to you.")

                    case "GHOST":
                        # Disconnect whoever is using a nickname of yours, so you can take it back
                        if user.nick is None:
                            continue
                        if len(args) != 3:
                            await bot.send_message(user, "Usage: /msg NickServ GHOST <nickname> <password>")
                            continue
                        ghost_nick, password = args[1], args[2]
                        try:
                            if not verify_password(c, ghost_nick, password):
                                await bot.send_message(user, "Incorrect password.")
                                continue
                        except UserNotFoundError:
                            await bot.send_message(user, f"{ghost_nick} is not a registered nickname.")
                            continue

                        ghost = find_user_from_nick(ghost_nick, ignore_case=True)
                        if ghost is None:
                            await bot.send_message(user, f"{ghost_nick} is not online.")
                            continue
                        if ghost is user:
                            await bot.send_message(user, "You can't ghost yourself.")
                            continue
                        if "B" in ghost.modes:
                            await bot.send_message(user, "Bots can't be ghosted.")
                            continue

                        reason = f"GHOST command used by {user.nick}"
                        with trio.move_on_after(1):
                            try:
                                await ghost.send(f"ERROR :Closing Link: {reason}")
                            except (trio.BrokenResourceError, trio.ClosedResourceError, OSError):
                                pass # already gone
                        logger.info("%s ghosted %s", user, ghost)
                        await ghost.terminate(reason)
                        await bot.send_message(user, f"{ghost_nick} has been ghosted, you can use that nickname now.")

                    case _:
                        await bot.send_message(user, f"Unknown command: {args[0]}")
