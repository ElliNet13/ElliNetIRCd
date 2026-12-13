from ellinetircd.PluginAPI import GenericContext, PluginType
from ellinetircd.utils import shutdown
from ellinetircd.user import BotUser, _unsafe_nicks
import trio
import logging
import shlex

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "OperServ"
PLUGIN_ID = "OperServ"

_unsafe_nicks.add("OperServ")

async def setup(context: GenericContext):
    async with trio.open_nursery() as nursery:
        async with BotUser(nursery) as bot:
            await bot.register("OperServ")
            async for user, channel, message in bot.messages():
                if channel:
                    continue

                if "B" in user.modes: # Bots can't use OperServ
                    continue

                if not "o" in user.modes:
                    await bot.send_message(user, "You must be an operator to use OperServ.")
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
                        await bot.send_message(user, "/msg OperServ shutdown - Shuts down the server")
                    
                    case "SHUTDOWN":
                        logger.warning("%s shut the server down", user)
                        await shutdown()
                        break

                    case _:
                        await bot.send_message(user, f"Unknown command: {args[0]}")
