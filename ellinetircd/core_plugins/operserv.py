"""OperServ: server administration for IRC operators."""

from __future__ import annotations

import logging
import shlex

from ellinetircd.plugins import PluginContext, PluginType

logger = logging.getLogger(__name__)

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "OperServ"
PLUGIN_ID = "OperServ"

HELP = [
    "Available commands:",
    "/msg OperServ SHUTDOWN - Shuts down the server",
    "/msg OperServ REHASH - Reads the opers and MOTD files again",
    "/msg OperServ PLUGINS - Lists the plugins",
]


async def setup(context: PluginContext) -> None:
    server = context.server
    async with context.create_bot("OperServ", "Operator services") as bot:
        context.ready()
        async for message in bot.messages():
            user = message.sender
            if user is None or not message.is_private or message.kind != "PRIVMSG" or user.is_bot:
                continue
            if not user.is_oper:
                await bot.send_notice(user, "You must be an operator to use OperServ.")
                continue
            try:
                args = shlex.split(message.text)
            except ValueError:  # unbalanced quotes
                await bot.send_notice(user, "Could not understand that, check your quotes.")
                continue
            if not args:
                continue

            match args[0].upper():
                case "HELP":
                    for line in HELP:
                        await bot.send_notice(user, line)
                case "SHUTDOWN":
                    logger.warning("%s shut the server down", user)
                    await server.shutdown("Server is shutting down")
                    return
                case "REHASH":
                    await server.rehash()
                    await bot.send_notice(user, "Done.")
                case "PLUGINS":
                    for loaded in server.plugins.loaded.values():
                        detail = f" ({loaded.error})" if loaded.error else ""
                        await bot.send_notice(
                            user, f"{loaded.plugin.id} {loaded.plugin.version}: {loaded.state}{detail}"
                        )
                case _:
                    await bot.send_notice(user, f"Unknown command: {args[0]}")
