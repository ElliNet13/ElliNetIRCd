from __future__ import annotations

import trio

from ellinetircd.server import Server
from tests.conftest import Connect


async def test_welcome(connect: Connect) -> None:
    client = await connect()
    messages = await client.register("alice")
    by_command = {m.command: m for m in messages}
    assert by_command["001"].params[0] == "alice"
    assert "Welcome to the TestNet Network, alice!~alice@127.0.0.1" in by_command["001"].params[1]
    assert by_command["004"].params[1] == "irc.test"
    isupport = " ".join(" ".join(m.params[1:-1]) for m in messages if m.command == "005")
    assert "CASEMAPPING=ascii" in isupport
    assert "CHANMODES=b,k,l,imnst" in isupport
    assert "PREFIX=(ov)@+" in isupport
    assert "NETWORK=TestNet" in isupport
    assert "251" in by_command
    assert messages[-1].command == "422"  # no MOTD file


async def test_motd_file(connect: Connect, server: Server) -> None:
    server.config.motd_file.write_text("Hello there\n")
    server.reload_files()
    client = await connect()
    messages = await client.register("alice")
    assert [m.params[-1] for m in messages if m.command == "372"] == ["- Hello there"]


async def test_nick_in_use_is_case_insensitive(connect: Connect) -> None:
    await connect("Alice")
    other = await connect()
    await other.send("NICK alice")
    assert (await other.expect("433")).params[1] == "alice"


async def test_invalid_nick(connect: Connect) -> None:
    client = await connect()
    for nick in ("1abc", "a b", "bad!nick", "x" * 31):
        await client.send(f"NICK :{nick}")
        assert (await client.expect("432")).params[1] == nick.split(" ")[0]


async def test_reserved_nick(connect: Connect) -> None:
    client = await connect()
    await client.send("NICK chanserv")
    assert (await client.expect("432")).params[-1] == "Erroneous nickname (reserved)"


async def test_commands_need_registration(connect: Connect) -> None:
    client = await connect()
    await client.send("JOIN #chan")
    assert (await client.expect("451")).params[-1] == "You have not registered"
    await client.send("FROBNICATE")
    assert (await client.expect("421")).params[1] == "FROBNICATE"


async def test_server_password(connect: Connect, server: Server) -> None:
    server.config.password = "hunter2"
    server.pass_limiter.max_failures = 3

    good = await connect()
    await good.register("alice", password="hunter2")

    bad = await connect()
    await bad.send("PASS wrong")
    assert (await bad.expect("464")).params[-1] == "Password incorrect"

    missing = await connect()
    await missing.send("NICK bob")
    await missing.send("USER bob 0 * :Bob")
    await missing.expect("464")
    assert await missing.closed()


async def test_password_brute_force_is_stopped(connect: Connect, server: Server) -> None:
    server.config.password = "hunter2"
    client = await connect()
    for _ in range(3):
        await client.send("PASS guess")
        await client.expect("464")
    await client.send("PASS hunter2")
    assert await client.closed()


async def test_ping(connect: Connect) -> None:
    client = await connect("alice")
    await client.send("PING token")
    pong = await client.expect("PONG")
    assert pong.params == ("irc.test", "token")


async def test_quit_closes(connect: Connect) -> None:
    client = await connect("alice")
    other = await connect("bob")
    await client.send("JOIN #a")
    await other.send("JOIN #a")
    await client.drain()
    await other.drain()
    await client.send("QUIT :bye now")
    error = await client.expect("ERROR")
    assert "Quit: bye now" in error.params[0]
    assert await client.closed()
    quit_message = await other.expect("QUIT")
    assert quit_message.params == ("Quit: bye now",)
    assert quit_message.source is not None and quit_message.source.startswith("alice!")


async def test_overlong_line(connect: Connect) -> None:
    client = await connect("alice")
    await client.send("PRIVMSG alice :" + "x" * 600)
    assert (await client.expect("417")).params[-1] == "Input line was too long"
    await client.send("PING still-here")
    await client.expect("PONG")


async def test_huge_garbage_does_not_kill_the_connection(connect: Connect) -> None:
    client = await connect("alice")
    await client.stream.send_all(b"A" * 50_000 + b"\r\n")
    await client.expect("417")
    await client.send("PING ok")
    await client.expect("PONG")


async def test_invalid_utf8_is_rejected(connect: Connect) -> None:
    client = await connect("alice")
    await client.stream.send_all(b"PRIVMSG alice :caf\xe9\r\n")
    fail = await client.expect("FAIL")
    assert fail.params[1] == "INVALID_UTF8"


async def test_excess_flood_disconnects(connect: Connect, server: Server) -> None:
    server.config.flood_burst = 5
    client = await connect()
    await client.send("\r\n".join(["PING x"] * 40))
    assert await client.closed()


async def test_idle_connection_is_pinged_then_dropped(config, nursery) -> None:  # type: ignore[no-untyped-def]
    config.timeout = 2
    config.ping_timeout = 1
    instance = Server(config)
    await nursery.start(instance.serve)
    from tests.conftest import Client

    client = Client(await trio.open_tcp_stream("127.0.0.1", instance.ports[0]))
    await client.register("alice")
    ping = await client.expect("PING", timeout=3)
    assert ping.params == ("irc.test",)
    assert await client.closed(timeout=3)
    await instance.shutdown()
    instance.accounts.close()
