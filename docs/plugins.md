# Writing plugins

A plugin is a Python module (or a `.lua` file, or a package) in one of the `plugin_dirs`. It describes itself with
a few module attributes and gets a single `PluginContext` in `setup`. Everything the plugin registers through the
context is taken back when it is unloaded.

```python
from ellinetircd.PluginAPI import CommandCall, PluginContext, PluginType

PLUGIN_NAME = "Hello"  # shown in logs
PLUGIN_ID = "hello"  # unique; also the [plugins.hello] config table
PLUGIN_TYPE = PluginType.COMMAND  # optional: GENERIC (default), COMMAND or LANGUAGE
PLUGIN_VERSION = "1.0"  # optional
PLUGIN_DEPENDS = []  # optional: ids that must be ready first


def setup(context: PluginContext) -> None:  # may be async
    greeting = context.config.get("greeting", "hello")

    @context.command("HELLO", help="HELLO [name]")
    def hello(call: CommandCall) -> None:
        call.user.notice(f"{greeting} {call.param(0, 'world')}")


def teardown(context: PluginContext) -> None:  # optional, runs on unload
    ...
```

`setup` may also run for as long as the plugin lives (a bot loop, for example). Call `context.ready()` once things
are registered so that plugins depending on yours can start; a plugin whose `setup` returns is ready by then.
A plugin that raises is logged and skipped, the server keeps running.

## The context

| Call | Does |
| --- | --- |
| `context.command(name, handler=None, *, min_params=0, phases=ACTIVE, oper_only=False, help="", override=False)` | Add a command. Works as a decorator. Handlers get a `CommandCall` and may be sync or async. |
| `context.on(EventType)` | Subscribe to an event, as a decorator. |
| `context.add_capability(name, value=None)` | Advertise an IRCv3 capability. |
| `context.add_isupport(token, value=None)` | Add a token to `005`. |
| `context.add_channel_mode(letter, description)` | A channel flag mode that the server stores and displays. |
| `context.add_user_mode(letter, description, self_settable=True)` | A user mode. |
| `context.reserve_nick(nick)` | Keep a nickname for bots. |
| `context.create_bot(nick, realname)` | A bot living in the server, used with `async with`. |
| `context.spawn(fn, *args)` / `context.every(seconds, fn)` | Background task / timer, stopped when the plugin unloads. |
| `context.provide(name, obj)` / `context.service(name)` | Share objects between plugins. |
| `context.add_language(language)` | Teach the server another plugin file type (`LANGUAGE` plugins). |
| `context.config` / `context.data_dir` | The `[plugins.<id>]` table and a private data folder. |
| `context.server` | The `Server`, for everything else. |

### Commands

`CommandCall` has `user`, `server`, `command`, `params`, `param(index, default="")` and `message` (the parsed line,
with its tags). Answer with `call.user.notice(text)` or `call.user.numeric(...)`. Raise `IRCError(Numeric.ERR_..., *params, text=...)` to answer with an error numeric. By default
commands are for fully registered users; `phases=` takes `REGISTERING`, `ACTIVE`, `REGISTERED` or `ANYTIME`.

### Events

Handlers receive one event object. Events that happen before the fact (`MessageSending`, `UserJoining`, ...)
are *cancellable*: call `event.cancel("reason")` to stop them, and `MessageSending.text` may be rewritten.

`ServerStarted`, `ServerStopping`, `Rehashed`, `UserConnected`, `UserRegistered`, `UserQuit`, `NickChanged`,
`UserIdentified`, `UserModeChanged`, `CommandReceived`, `MessageSending`, `ChannelCreated`, `ChannelDestroyed`,
`UserJoining`, `UserJoined`, `UserParted`, `UserKicked`, `TopicChanged`, `ChannelModeChanged`.

### Bots

```python
async def setup(context):
    async with context.create_bot("EchoBot", "Echoes what you say") as bot:
        await bot.join("#lobby")
        context.ready()
        async for message in bot.messages():
            if message.is_private and message.kind == "PRIVMSG" and message.sender is not None:
                await bot.privmsg(message.sender, message.text)
```

Bots have the `B` mode and cannot be impersonated: their nicknames are reserved while they exist, and the `B`
and `r` modes can only be set by the server.

## Lua

```lua
PLUGIN_NAME = "Lua hello"
PLUGIN_ID = "lua_hello"
PLUGIN_TYPE = Enum.PluginType.COMMAND

function setup(context)
    context:command("LUAHELLO", function(call)
        call:reply("You sent " .. call.count .. " parameter(s), the first is " .. (call.args[1] or "none"))
    end)
end
```

`call.args` is a 1-based table, `call.count` its length, `call.user` the user and `call:reply(text)` sends a notice.

## Other languages

A `LANGUAGE` plugin calls `context.add_language(...)` with a `Language` that says which file extensions it handles
(`check`) and builds a `Plugin` from the file (`create_plugin`). `ellinetircd/test_plugins/LANGUAGE.py` is a complete example.
