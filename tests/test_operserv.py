from __future__ import annotations

import pytest

from ellinetircd.config import Config
from tests.conftest import Client, Connect


@pytest.fixture
def config(config: Config) -> Config:
    config.opers_file.write_text("opers:\n  - boss\n")
    return config


async def operserv(client: Client, text: str, wait: float = 0.4) -> list[str]:
    await client.drain(0.05)
    await client.send(f"PRIVMSG OperServ :{text}")
    return [m.params[-1] for m in await client.drain(wait) if m.command == "NOTICE"]


async def test_only_operators_may_use_it(connect: Connect) -> None:
    alice = await connect("alice")
    assert await operserv(alice, "STATS") == ["You must be an operator to use OperServ."]
    assert await operserv(alice, "KILL bob") == ["You must be an operator to use OperServ."]


async def test_help_usage_and_unknown(connect: Connect) -> None:
    boss = await connect("boss")
    help_text = " ".join(await operserv(boss, "HELP"))
    for name in ("KILL", "GLOBAL", "STATS", "INFO", "DROP", "RESETPASS", "UNLOAD", "SHUTDOWN", "CHANNELS"):
        assert name in help_text
    assert any("Usage: /msg OperServ KILL" in line for line in await operserv(boss, "HELP KILL"))
    assert await operserv(boss, "KILL") == ["Usage: /msg OperServ KILL <nickname> [reason]"]
    assert "Unknown command" in (await operserv(boss, "DANCE"))[0]
    assert "check your quotes" in (await operserv(boss, 'KILL "bob'))[0]


async def test_stats_info_and_channels(connect: Connect) -> None:
    boss = await connect("boss")
    alice = await connect("alice")
    await alice.send("JOIN #secret")
    await alice.send("MODE #secret +s")
    await boss.drain()

    stats = " ".join(await operserv(boss, "STATS"))
    assert "Up for" in stats and "Registered accounts: 0" in stats and "Users: 2 (1 operators)" in stats

    info = await operserv(boss, "INFO alice")
    assert info[0].startswith("alice!~alice@127.0.0.1")
    assert any(line == "Channels: #secret" for line in info)
    assert any(line == "Account: none" for line in info)
    assert "not online" in (await operserv(boss, "INFO ghost"))[0]

    listing = await operserv(boss, "CHANNELS")
    assert listing and listing[0].startswith("#secret: 1 member(s)")  # secret channels are visible to operators


async def test_kill(connect: Connect) -> None:
    boss = await connect("boss")
    alice = await connect("alice")
    watcher = await connect("watcher")
    for client in (alice, watcher):
        await client.send("JOIN #room")
    await watcher.drain()

    assert "can't kill yourself" in (await operserv(boss, "KILL boss"))[0]
    assert "Bots can't be killed" in (await operserv(boss, "KILL NickServ"))[0]
    assert "has been disconnected" in (await operserv(boss, "KILL alice being rude"))[0]
    assert await alice.closed()
    quit_message = await watcher.expect("QUIT")
    assert quit_message.params == ("Killed by boss: being rude",)


async def test_global_notice(connect: Connect) -> None:
    boss = await connect("boss")
    alice = await connect("alice")
    bob = await connect("bob")
    await alice.drain()
    await bob.drain()
    assert "Sent to 3 user(s)." in await operserv(boss, "GLOBAL maintenance at noon")
    for client in (alice, bob):
        notice = await client.expect("NOTICE")
        assert notice.params[-1] == "[Global notice from boss] maintenance at noon"


async def test_drop_and_resetpass(connect: Connect) -> None:
    boss = await connect("boss")
    alice = await connect("alice")
    await alice.send("PRIVMSG NickServ :REGISTER hunter22")
    await alice.drain()
    await alice.send("QUIT")
    assert await alice.closed()

    assert "at least 8" in (await operserv(boss, "RESETPASS alice short"))[0]
    assert "no account" in (await operserv(boss, "RESETPASS nobody longenough"))[0]
    assert "has been changed" in (await operserv(boss, "RESETPASS alice brandnewpass"))[0]

    again = await connect()
    await again.register("alice")
    await again.send("PRIVMSG NickServ :IDENTIFY hunter22")
    assert (await again.expect("NOTICE")).params[-1] != "Login successful."
    await again.drain()
    await again.send("PRIVMSG NickServ :IDENTIFY brandnewpass")
    notices = [m.params[-1] for m in await again.drain(0.5) if m.command == "NOTICE"]
    assert "Login successful." in notices

    assert "has been deleted" in (await operserv(boss, "DROP alice"))[0]
    assert "no account" in (await operserv(boss, "DROP alice"))[0]


async def test_plugins_and_unload(connect: Connect) -> None:
    boss = await connect("boss")
    listing = " ".join(await operserv(boss, "PLUGINS"))
    assert "NickServ" in listing and "OperServ" in listing
    assert "can't unload itself" in (await operserv(boss, "UNLOAD operserv"))[0]
    assert "no plugin" in (await operserv(boss, "UNLOAD nothing"))[0]
    assert "has been unloaded" in (await operserv(boss, "UNLOAD nickserv"))[0]
    await boss.send("PRIVMSG NickServ :HELP")
    await boss.expect("401")


async def test_rehash(connect: Connect) -> None:
    boss = await connect("boss")
    assert (await operserv(boss, "REHASH"))[-1] == "Done."


async def test_shutdown_stops_the_server(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    boss = await connect("boss")
    alice = await connect("alice")
    await boss.send("PRIVMSG OperServ :SHUTDOWN scheduled restart")
    assert await alice.closed()
    assert await boss.closed()
    assert server.stopping
