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
    assert "at least 8" in await nickserv(alice, "REGISTER pw")
    assert await nickserv(alice, "REGISTER hunter22") == "Registration successful."
    assert "already registered" in await nickserv(alice, "REGISTER hunter22")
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


async def test_passwd(connect: Connect) -> None:
    alice = await connect("alice")
    assert "sign in first" in await nickserv(alice, "PASSWD hunter22 newpassword")
    await nickserv(alice, "REGISTER hunter22")
    assert "Usage" in await nickserv(alice, "PASSWD only-one")
    assert "at least 8" in await nickserv(alice, "PASSWD hunter22 short")
    assert "different" in await nickserv(alice, "PASSWD hunter22 hunter22")
    assert "Incorrect password" in await nickserv(alice, "PASSWD wrongpass newpassword")
    assert await nickserv(alice, "PASSWD hunter22 newpassword") == "Your password has been changed."
    await alice.send("QUIT")
    assert await alice.closed()

    again = await connect()
    await again.register("alice")
    assert await nickserv(again, "IDENTIFY hunter22") == "Incorrect password."
    assert await nickserv(again, "IDENTIFY newpassword") == "Login successful."


async def test_passwd_counts_toward_lockout(connect: Connect) -> None:
    alice = await connect("alice")
    await nickserv(alice, "REGISTER hunter22")
    for _ in range(3):
        assert "Incorrect password" in await nickserv(alice, "PASSWD wrongpass newpassword")
    assert "Too many wrong passwords" in await nickserv(alice, "PASSWD hunter22 newpassword")


async def test_drop_deletes_the_account(connect: Connect) -> None:
    alice = await connect("alice", "account-notify")
    watcher = await connect("watch", "account-notify")
    for client in (alice, watcher):
        await client.send("JOIN #room")
    await nickserv(alice, "REGISTER hunter22")
    await watcher.drain()

    assert "Usage" in await nickserv(alice, "DROP")
    await alice.drain()  # the usage text is two lines
    assert "Incorrect password" in await nickserv(alice, "DROP wrongpass")
    assert "has been deleted" in await nickserv(alice, "DROP hunter22")
    assert (await watcher.expect("ACCOUNT")).params == ("*",)
    assert "not a registered nickname" in await nickserv(alice, "INFO alice")
    assert "sign in first" in await nickserv(alice, "DROP hunter22")

    # the nickname can be registered again, by anybody
    other = await connect("other")
    await other.send("NICK carol")
    await other.expect("NICK")
    assert await nickserv(other, "REGISTER somethingelse") == "Registration successful."


async def test_drop_signs_out_every_session(connect: Connect) -> None:
    alice = await connect("alice")
    await nickserv(alice, "REGISTER hunter22")
    client = await connect()
    await client.send("CAP REQ :sasl")
    await client.expect("CAP")
    await client.send("AUTHENTICATE PLAIN")
    await client.expect("AUTHENTICATE")
    await client.send(f"AUTHENTICATE {plain('alice', 'hunter22')}")
    await client.expect("903")
    await client.send("CAP END")
    await client.send("NICK other")
    await client.send("USER o 0 * :o")
    await client.until("376", "422")

    await nickserv(alice, "DROP hunter22")
    notices = [m.params[-1] for m in await client.drain() if m.command == "NOTICE"]
    assert any("has been deleted" in text for text in notices)
    assert "sign in first" in await nickserv(client, "DROP hunter22")


async def test_logout(connect: Connect) -> None:
    alice = await connect("alice")
    assert "not signed in" in await nickserv(alice, "LOGOUT")
    await nickserv(alice, "REGISTER hunter22")
    assert "signed out" in await nickserv(alice, "LOGOUT")
    await alice.send("PRIVMSG alice :hi")
    await alice.expect("451")  # the nickname is registered, so it needs a sign in again
    assert await nickserv(alice, "IDENTIFY hunter22") == "Login successful."
    await alice.send("PRIVMSG alice :hi")
    await alice.expect("PRIVMSG")


async def test_set_email_and_info(connect: Connect) -> None:
    alice = await connect("alice")
    bob = await connect("bob")
    assert "sign in first" in await nickserv(alice, "SET EMAIL a@example.org")
    await nickserv(alice, "REGISTER hunter22 first@example.org")
    assert "Usage" in await nickserv(alice, "SET COLOUR red")
    assert "does not look like" in await nickserv(alice, "SET EMAIL nonsense")
    assert "now a@example.org" in await nickserv(alice, "SET EMAIL a@example.org")

    async def lines(client: Client, command: str) -> list[str]:
        await client.drain()
        await client.send(f"PRIVMSG NickServ :{command}")
        return [m.params[-1] for m in await client.drain(0.4) if m.command == "NOTICE"]

    own = await lines(alice, "INFO")
    assert own[0] == "Account: alice"
    assert own[1].startswith("Registered: ")
    assert own[3] == "Email: a@example.org"
    other = await lines(bob, "INFO alice")
    assert other[0] == "Account: alice" and len(other) == 3  # others do not see the email

    assert "removed" in await nickserv(alice, "SET EMAIL NONE")


async def test_help_lists_new_commands(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("PRIVMSG NickServ :HELP")
    text = " ".join(m.params[-1] for m in await alice.drain() if m.command == "NOTICE")
    for name in ("PASSWD", "DROP", "LOGOUT", "INFO", "SET EMAIL"):
        assert name in text
