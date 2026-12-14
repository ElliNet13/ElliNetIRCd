"""Example: a bot that greets channels it is invited to and echoes private messages."""

from ellinetircd.PluginAPI import PluginContext, PluginType, UserJoined

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "Test bot"
PLUGIN_ID = "test_bot"


async def setup(context: PluginContext) -> None:
    async with context.create_bot("TestBot", "Example bot") as bot:
        await bot.join("#test")

        @context.on(UserJoined)
        async def greet(event: UserJoined) -> None:
            if event.channel.name == "#test" and event.user is not bot:
                await bot.privmsg("#test", f"Welcome, {event.user.nick}!")

        context.ready()
        async for message in bot.messages():
            if message.is_private and message.kind == "PRIVMSG" and message.sender is not None:
                await bot.privmsg(message.sender, f"You said: {message.text}")
