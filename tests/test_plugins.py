from __future__ import annotations

from pathlib import Path

import pytest

from ellinetircd.config import Config
from tests.conftest import Connect

FILES = {
    "hello.py": """
from ellinetircd.PluginAPI import CommandCall, PluginContext, PluginType

PLUGIN_TYPE = PluginType.COMMAND
PLUGIN_NAME = "Hello"
PLUGIN_ID = "hello"


def setup(context: PluginContext) -> None:
    context.add_capability("example/thing", "v1")
    context.add_isupport("EXAMPLE", "yes")
    context.reserve_nick("Reserved")
    greeting = context.config.get("greeting", "hello")

    @context.command("HELLO", help="HELLO [name]")
    def hello(call: CommandCall) -> None:
        call.user.notice(f"{greeting} {call.param(0, 'world')}")

    @context.command("SLOW", min_params=1)
    async def slow(call: CommandCall) -> None:
        call.user.notice("async " + call.param(0))
""",
    "censor.py": """
from ellinetircd.PluginAPI import MessageSending, PluginContext, PluginType

PLUGIN_TYPE = PluginType.GENERIC
PLUGIN_NAME = "Censor"
PLUGIN_ID = "censor"


def setup(context: PluginContext) -> None:
    @context.on(MessageSending)
    def check(event: MessageSending) -> None:
        if "badword" in event.text:
            event.cancel("no swearing")
        event.text = event.text.replace("heck", "h*ck")
""",
    "base.py": """
from ellinetircd.PluginAPI import PluginContext

PLUGIN_NAME = "Base"
PLUGIN_ID = "base"


def setup(context: PluginContext) -> None:
    context.provide("greeter", lambda name: f"greetings, {name}")
    context.ready()
""",
    "dependent.py": """
from ellinetircd.PluginAPI import CommandCall, PluginContext, PluginType

PLUGIN_TYPE = PluginType.COMMAND
PLUGIN_NAME = "Dependent"
PLUGIN_ID = "dependent"
PLUGIN_DEPENDS = ["base"]


def setup(context: PluginContext) -> None:
    @context.command("GREET")
    def greet(call: CommandCall) -> None:
        call.user.notice(context.service("greeter")(call.user.nick))
""",
    "broken.py": """
PLUGIN_NAME = "Broken"
PLUGIN_ID = "broken"


def setup(context):
    raise RuntimeError("this plugin is broken on purpose")
""",
    "missing.py": """
PLUGIN_NAME = "Missing dependency"
PLUGIN_ID = "missing"
PLUGIN_DEPENDS = ["does_not_exist"]


def setup(context):
    @context.command("NEVER")
    def never(call):
        pass
""",
    "bot.py": """
from ellinetircd.PluginAPI import PluginContext

PLUGIN_NAME = "Echo bot"
PLUGIN_ID = "echo_bot"


async def setup(context: PluginContext) -> None:
    async with context.create_bot("EchoBot", "Echoes") as bot:
        context.ready()
        async for message in bot.messages():
            if message.is_private and message.sender is not None and message.kind == "PRIVMSG":
                await bot.privmsg(message.sender, message.text.upper())
""",
    "lua_methods.lua": """
PLUGIN_NAME = "Lua methods"
PLUGIN_ID = "lua_methods"
PLUGIN_TYPE = Enum.PluginType.COMMAND

function setup(context)
    context:command("LUAUSER", function(call)
        call.user:notice("nick is " .. call.user.nick)
        call.user.notice(call.user, "explicit self works too")
    end)
end
""",
    "lua_hello.lua": """
PLUGIN_NAME = "Lua hello"
PLUGIN_ID = "lua_hello"
PLUGIN_TYPE = Enum.PluginType.COMMAND

function setup(context)
    context:command("LUAHELLO", function(call)
        call:reply("lua " .. call.count .. " " .. (call.args[1] or "none"))
    end)
end
""",
}


@pytest.fixture
def plugin_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "plugins"
    directory.mkdir()
    for name, source in FILES.items():
        (directory / name).write_text(source)
    return directory


@pytest.fixture
def config(config: Config, plugin_dir: Path) -> Config:
    config.plugin_dirs = [plugin_dir]
    config.plugins = {"hello": {"greeting": "howdy"}}
    return config


async def test_command_plugin_with_config(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("HELLO bob")
    assert (await alice.expect("NOTICE")).params[-1] == "howdy bob"
    await alice.send("HELLO")
    assert (await alice.expect("NOTICE")).params[-1] == "howdy world"


async def test_async_command_and_min_params(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("SLOW x")
    assert (await alice.expect("NOTICE")).params[-1] == "async x"
    await alice.send("SLOW")
    await alice.expect("461")


async def test_plugin_capability_and_isupport(connect: Connect) -> None:
    client = await connect()
    await client.send("CAP LS 302")
    assert "example/thing=v1" in (await client.expect("CAP")).params[-1].split()
    await client.send("CAP END")
    await client.send("NICK alice")
    await client.send("USER a 0 * :a")
    assert any("EXAMPLE=yes" in m.params for m in await client.until("376", "422") if m.command == "005")


async def test_plugin_reserved_nick(connect: Connect) -> None:
    client = await connect()
    await client.send("NICK reserved")
    await client.expect("432")


async def test_events_can_cancel_and_rewrite(connect: Connect) -> None:
    alice = await connect("alice")
    bob = await connect("bob")
    await alice.send("PRIVMSG bob :what the heck")
    assert (await bob.expect("PRIVMSG")).params[-1] == "what the h*ck"
    await alice.send("PRIVMSG bob :a badword")
    assert not await bob.drain()


async def test_dependencies_start_in_order(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("GREET")
    assert (await alice.expect("NOTICE")).params[-1] == "greetings, alice"


async def test_broken_and_unsatisfiable_plugins_do_not_stop_the_server(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    alice = await connect("alice")
    await alice.send("NEVER")
    await alice.expect("421")
    await alice.send("HELLO")
    await alice.expect("NOTICE")
    states = {plugin_id: loaded.state for plugin_id, loaded in server.plugins.loaded.items()}
    assert states["hello"] in ("running", "ready")
    assert states.get("broken") in (None, "failed")
    assert states.get("missing") in (None, "failed")


async def test_bot_plugin(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("PRIVMSG EchoBot :shout this")
    reply = await alice.expect("PRIVMSG")
    assert reply.source is not None and reply.source.startswith("EchoBot!")
    assert reply.params == ("alice", "SHOUT THIS")
    await alice.send("NICK EchoBot")
    await alice.expect("433")
    await alice.send("WHOIS EchoBot")
    assert any(m.command == "335" for m in await alice.until("318"))  # bots announce themselves


async def test_lua_plugin(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("LUAHELLO a b")
    assert (await alice.expect("NOTICE")).params[-1] == "lua 2 a"
    await alice.send("LUAHELLO")
    assert (await alice.expect("NOTICE")).params[-1] == "lua 0 none"


async def test_unload_takes_everything_back(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    alice = await connect("alice")
    assert await server.plugins.unload("hello")
    assert not await server.plugins.unload("hello")
    await alice.send("HELLO")
    await alice.expect("421")
    await alice.send("NICK reserved")
    assert (await alice.expect("NICK")).params == ("reserved",)
    assert "example/thing" not in server.capabilities


async def test_unload_bot_removes_it(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    alice = await connect("alice")
    await server.plugins.unload("echo_bot")
    await alice.send("PRIVMSG EchoBot :hi")
    await alice.expect("401")


async def test_lua_methods_of_python_objects(connect: Connect) -> None:
    # call.user:notice(...) is a method call on a Python object, with and without the explicit self
    alice = await connect("alice")
    await alice.send("LUAUSER")
    notices = [m.params[-1] for m in await alice.drain(0.4) if m.command == "NOTICE"]
    assert notices == ["nick is alice", "explicit self works too"]
