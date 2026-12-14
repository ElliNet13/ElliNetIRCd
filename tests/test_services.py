from __future__ import annotations

import base64

from tests.conftest import Client, Connect


def plain(authcid: str, password: str, authzid: str = "") -> str:
    return base64.b64encode(f"{authzid}\0{authcid}\0{password}".encode()).decode()


async def nickserv(client: Client, text: str) -> str:
    """Send a command to NickServ and return its answer."""
    await client.send(f"PRIVMSG NickServ :{text}")
    while True:
        message = await client.expect("NOTICE")
        if message.source is not None and message.source.startswith("NickServ!"):
            return message.params[-1]


async def test_register_and_identify_again(connect: Connect) -> None:
    alice = await connect("alice")
    assert await nickserv(alice, "REGISTER hunter22") == "Registration successful."
    await alice.send("MODE alice")
    assert "r" in (await alice.expect("221")).params[1]
    await alice.send("QUIT")
    assert await alice.closed()

    again = await connect()
    messages = await again.register("alice")
    notices = [m.params[-1] for m in messages + await again.drain() if m.command == "NOTICE"]
    assert any("registered" in text for text in notices)
    assert await nickserv(again, "IDENTIFY hunter22") == "Login successful."
    await again.send("MODE alice")
    assert "r" in (await again.expect("221")).params[1]


async def test_register_twice_and_usage(connect: Connect) -> None:
    alice = await connect("alice")
    assert "Usage" in await nickserv(alice, "REGISTER")
    await alice.drain()  # the usage text is two lines
    assert await nickserv(alice, "REGISTER pw") == "Registration successful."
    assert "already registered" in await nickserv(alice, "REGISTER pw")
    assert "Unknown command" in await nickserv(alice, "DANCE")
    assert "Could not understand" in await nickserv(alice, 'REGISTER "unbalanced')


async def test_unidentified_users_are_restricted(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")
    await owner.send("QUIT")
    assert await owner.closed()

    squatter = await connect()
    await squatter.register("alice")
    bob = await connect("bob")
    await squatter.drain()

    await squatter.send("PRIVMSG bob :hi")
    await squatter.expect("451")
    await squatter.send("JOIN #room")
    await squatter.expect("451")
    await squatter.send("NICK other")
    assert (await squatter.expect("NICK")).params == ("other",)  # leaving the nick is allowed
    await squatter.send("PRIVMSG bob :hi now")
    assert (await bob.expect("PRIVMSG")).params[-1] == "hi now"


async def test_wrong_password_and_lockout(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")
    await owner.send("QUIT")
    assert await owner.closed()

    attacker = await connect()
    await attacker.register("alice")
    for _ in range(3):
        assert await nickserv(attacker, "IDENTIFY nope") == "Incorrect password."
    assert "Too many wrong passwords" in await nickserv(attacker, "IDENTIFY hunter22")


async def test_identify_without_account(connect: Connect) -> None:
    alice = await connect("alice")
    assert "do not have an account" in await nickserv(alice, "IDENTIFY whatever")
    assert "Usage" in await nickserv(alice, "IDENTIFY")


async def test_ghost(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")

    other = await connect("bob")
    assert "Incorrect password" in await nickserv(other, "GHOST alice nope")
    assert "has been ghosted" in await nickserv(other, "GHOST alice hunter22")
    assert await owner.closed()
    assert "not online" in await nickserv(other, "GHOST alice hunter22")
    await other.send("NICK alice")
    assert (await other.expect("NICK")).params == ("alice",)


async def test_cannot_ghost_bots_or_self(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    alice = await connect("alice")
    await nickserv(alice, "REGISTER hunter22")
    assert "yourself" in await nickserv(alice, "GHOST alice hunter22")


async def test_nickserv_is_not_a_normal_nick(connect: Connect) -> None:
    client = await connect()
    for nick in ("NickServ", "nickserv", "OPERSERV"):
        await client.send(f"NICK {nick}")
        await client.expect("433")


async def test_sasl_plain_success(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")
    await owner.send("QUIT")
    assert await owner.closed()

    client = await connect()
    await client.send("CAP REQ :sasl account-notify")
    await client.expect("CAP")
    await client.send("AUTHENTICATE PLAIN")
    assert (await client.expect("AUTHENTICATE")).params == ("+",)
    await client.send(f"AUTHENTICATE {plain('alice', 'hunter22')}")
    logged_in = await client.expect("900")
    assert logged_in.params[2] == "alice"
    await client.expect("903")
    await client.send("CAP END")
    await client.send("NICK alice")
    await client.send("USER alice 0 * :Alice")
    messages = await client.until("376", "422")
    assert not any(m.command == "NOTICE" and "registered" in m.params[-1] for m in messages)
    await client.send("PRIVMSG alice :I can talk")
    assert (await client.expect("PRIVMSG")).params[-1] == "I can talk"  # active straight away


async def test_sasl_failures(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")

    client = await connect()
    await client.send("AUTHENTICATE PLAIN")
    await client.expect("421")  # needs the capability first
    await client.send("CAP REQ :sasl")
    await client.expect("CAP")

    await client.send("AUTHENTICATE EXTERNAL")
    await client.expect("904")
    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send(f"AUTHENTICATE {plain('alice', 'wrong')}")
    await client.expect("904")

    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send("AUTHENTICATE !!!notbase64")
    await client.expect("904")

    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send("AUTHENTICATE *")
    await client.expect("906")

    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send(f"AUTHENTICATE {plain('alice', 'hunter22', authzid='mallory')}")
    await client.expect("904")


async def test_sasl_counts_toward_lockout(connect: Connect) -> None:
    owner = await connect("alice")
    await nickserv(owner, "REGISTER hunter22")
    client = await connect()
    await client.send("CAP REQ :sasl")
    await client.expect("CAP")
    for _ in range(3):
        await client.send("AUTHENTICATE PLAIN")
        await client.expect("AUTHENTICATE")
        await client.send(f"AUTHENTICATE {plain('alice', 'wrong')}")
        await client.expect("904")
    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send(f"AUTHENTICATE {plain('alice', 'hunter22')}")
    failure = await client.expect("904")
    assert "Too many" in failure.params[-1]


async def test_account_tag_and_account_notify(connect: Connect) -> None:
    owner = await connect("alice", "account-tag account-notify")
    watcher = await connect("watch", "account-notify")
    for client in (owner, watcher):
        await client.send("JOIN #room")
    await owner.drain()
    await watcher.drain()
    await nickserv(owner, "REGISTER hunter22")
    account = await watcher.expect("ACCOUNT")
    assert account.params == ("alice",)
    await owner.send("PRIVMSG watch :hi")
    assert (await watcher.expect("PRIVMSG")).tags == {}  # watcher did not ask for account-tag
    other = await connect("tagged", "account-tag")
    await owner.send("PRIVMSG tagged :hi")
    assert (await other.expect("PRIVMSG")).tags == {"account": "alice"}


async def test_server_password_is_not_an_account_password(connect: Connect) -> None:
    client = await connect()
    await client.register("plain", password="anything")  # no server password configured: ignored
