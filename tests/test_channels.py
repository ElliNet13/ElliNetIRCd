from __future__ import annotations

from ellinetircd.protocol.message import Message
from tests.conftest import Client, Connect


async def two(connect: Connect, caps: str = "") -> tuple[Client, Client]:
    alice = await connect("alice", caps)
    bob = await connect("bob", caps)
    return alice, bob


def names_of(messages: list[Message]) -> list[str]:
    return [name for m in messages if m.command == "353" for name in m.params[-1].split()]


async def test_join_creates_channel_with_op(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("JOIN #room")
    messages = await alice.until("366")
    assert messages[0].command == "JOIN" and messages[0].source is not None
    assert names_of(messages) == ["@alice"]


async def test_join_and_message(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await alice.until("366")
    await bob.send("JOIN #room")
    messages = await bob.until("366")
    assert sorted(names_of(messages)) == ["@alice", "bob"]
    assert (await alice.expect("JOIN")).source.startswith("bob!")  # type: ignore[union-attr]

    await alice.send("PRIVMSG #room :hi bob")
    message = await bob.expect("PRIVMSG")
    assert message.params == ("#room", "hi bob")
    assert not await alice.drain()  # no echo without echo-message


async def test_channel_names_are_case_insensitive(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #Room")
    await alice.until("366")
    await bob.send("JOIN #rOOm")
    messages = await bob.until("366")
    assert len(names_of(messages)) == 2
    await alice.send("PRIVMSG #ROOM :x")
    await bob.expect("PRIVMSG")


async def test_part_and_empty_channel_is_removed(connect: Connect, server) -> None:  # type: ignore[no-untyped-def]
    alice = await connect("alice")
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("PART #room :later")
    part = await alice.expect("PART")
    assert part.params == ("#room", "later")
    assert server.find_channel("#room") is None
    await alice.send("PART #room")
    await alice.expect("403")
    await alice.send("JOIN #other")
    await alice.until("366")
    await alice.send("PART #room")
    await alice.expect("403")


async def test_topic(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.drain()
    await bob.drain()

    await alice.send("TOPIC #room")
    assert (await alice.expect("331")).params[-1] == "No topic is set"
    await bob.send("TOPIC #room :bob tries")
    assert (await bob.expect("482")).params[1] == "#room"

    await alice.send("TOPIC #room :Welcome")
    assert (await bob.expect("TOPIC")).params == ("#room", "Welcome")
    await bob.send("JOIN #room")
    await bob.send("TOPIC #room")
    assert (await bob.expect("332")).params[-1] == "Welcome"
    assert (await bob.expect("333")).params[1] == "#room"

    await alice.send("MODE #room -t")
    await alice.drain()
    await bob.send("TOPIC #room :open now")
    assert (await alice.expect("TOPIC")).params[-1] == "open now"


async def test_no_external_messages_and_moderated(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await alice.until("366")
    await bob.send("PRIVMSG #room :hello")
    assert (await bob.expect("404")).params[1] == "#room"

    await bob.send("JOIN #room")
    await bob.until("366")
    await alice.send("MODE #room +m")
    await alice.drain()
    await bob.drain()
    await bob.send("PRIVMSG #room :muted")
    await bob.expect("404")
    await alice.send("MODE #room +v bob")
    await bob.expect("MODE")
    await bob.send("PRIVMSG #room :voiced")
    assert (await alice.expect("PRIVMSG")).params[-1] == "voiced"


async def test_mode_query_and_changes(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("MODE #room")
    mode = await alice.expect("324")
    assert mode.params[1:] == ("#room", "+nt")
    await alice.expect("329")

    await alice.send("MODE #room +ikl secret 5")
    changed = await alice.expect("MODE")
    assert changed.params == ("#room", "+ikl", "secret", "5")
    await alice.send("MODE #room")
    assert (await alice.expect("324")).params[1:] == ("#room", "+intkl", "secret", "5")

    await bob.send("MODE #room +m")
    await bob.expect("482")
    await bob.send("MODE #room +z")
    await bob.expect("472")


async def test_key_limit_invite_only(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("MODE #room +k secret")
    await bob.send("JOIN #room")
    await bob.expect("475")
    await bob.send("JOIN #room wrong")
    await bob.expect("475")
    await bob.send("JOIN #room secret")
    await bob.until("366")
    await bob.send("PART #room")
    await bob.expect("PART")

    await alice.send("MODE #room -k+l secret 1")
    await bob.send("JOIN #room")
    await bob.expect("471")
    await alice.send("MODE #room -l+i")
    await bob.send("JOIN #room")
    await bob.expect("473")
    await alice.send("INVITE bob #room")
    assert (await alice.expect("341")).params[1:3] == ("bob", "#room")
    invite = await bob.expect("INVITE")
    assert invite.params == ("bob", "#room")
    await bob.send("JOIN #room")
    await bob.until("366")


async def test_ban_and_kick(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.drain()
    await bob.drain()

    await bob.send("KICK #room alice")
    await bob.expect("482")

    await alice.send("MODE #room +b bob")
    assert (await alice.expect("MODE")).params == ("#room", "+b", "bob!*@*")
    await alice.send("MODE #room b")
    ban = await alice.expect("367")
    assert ban.params[2] == "bob!*@*"
    await alice.expect("368")

    await alice.send("KICK #room bob :out")
    kick = await bob.expect("KICK")
    assert kick.params == ("#room", "bob", "out")
    await bob.send("JOIN #room")
    await bob.expect("474")

    await alice.send("MODE #room -b bob!*@*")
    await bob.send("JOIN #room")
    await bob.until("366")


async def test_kick_errors(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("KICK #nope bob")
    await alice.expect("403")
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("KICK #room bob")
    assert (await alice.expect("441")).params[1:3] == ("bob", "#room")
    await bob.send("KICK #room alice")
    await bob.expect("442")


async def test_oper_option_op_and_deop(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.drain()
    await bob.drain()
    await alice.send("MODE #room +o bob")
    assert (await bob.expect("MODE")).params == ("#room", "+o", "bob")
    await alice.drain()
    await bob.send("MODE #room -o alice")
    assert (await alice.expect("MODE")).params == ("#room", "-o", "alice")
    await bob.send("MODE #room +o ghost")
    await bob.expect("401")


async def test_list_hides_secret_channels(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #public")
    await alice.send("JOIN #hidden")
    await alice.drain()
    await alice.send("MODE #hidden +s")
    await alice.send("TOPIC #public :a topic")
    await alice.drain()
    await bob.send("LIST")
    messages = await bob.until("323")
    assert [m.params[1] for m in messages if m.command == "322"] == ["#public"]
    await alice.send("LIST")
    messages = await alice.until("323")
    assert sorted(m.params[1] for m in messages if m.command == "322") == ["#hidden", "#public"]
    await bob.send("NAMES #hidden")
    await bob.expect("366")
    await bob.send("TOPIC #hidden")
    await bob.expect("403")


async def test_invisible_users_in_who(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("MODE alice +i")
    await alice.expect("MODE")
    await bob.send("WHO *")
    visible = [m.params[5] for m in (await bob.until("315")) if m.command == "352"]
    assert "bob" in visible and "alice" not in visible
    await bob.send("WHO alice")
    assert not [m for m in (await bob.until("315")) if m.command == "352"]


async def test_who_and_whois(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.drain()
    await bob.drain()
    await bob.send("WHO #room")
    rows = [m for m in await bob.until("315") if m.command == "352"]
    assert [(m.params[5], m.params[6]) for m in rows] == [("alice", "H@"), ("bob", "H")]

    await bob.send("WHOIS alice")
    messages = await bob.until("318")
    by = {m.command: m for m in messages}
    assert by["311"].params[1:3] == ("alice", "~alice")
    assert by["319"].params[-1] == "@#room"
    assert "330" not in by
    await bob.send("WHOIS nobody")
    await bob.expect("401")


async def test_away_and_privmsg_reply(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("AWAY :gone fishing")
    await alice.expect("306")
    await bob.send("PRIVMSG alice :hello")
    assert (await bob.expect("301")).params[-1] == "gone fishing"
    await alice.expect("PRIVMSG")
    await alice.send("AWAY")
    await alice.expect("305")


async def test_privmsg_errors(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("PRIVMSG")
    await alice.expect("411")
    await alice.send("PRIVMSG alice")
    await alice.expect("412")
    await alice.send("PRIVMSG ghost :hi")
    await alice.expect("401")
    await alice.send("PRIVMSG #nope :hi")
    await alice.expect("403")
    await alice.send("PRIVMSG a,b,c,d,e :hi")
    await alice.expect("407")
    await alice.send("NOTICE ghost :hi")
    await alice.send("PING x")
    assert (await alice.until("PONG"))[0].command == "PONG"  # no error for the notice


async def test_statusmsg(connect: Connect) -> None:
    alice, bob = await two(connect)
    carol = await connect("carol")
    for client in (alice, bob, carol):
        await client.send("JOIN #room")
    await alice.send("MODE #room +v bob")
    for client in (alice, bob, carol):
        await client.drain()
    await alice.send("PRIVMSG @#room :ops only")
    await alice.send("PRIVMSG +#room :voiced and up")
    await alice.send("PRIVMSG #room :everyone")
    assert [m.params[-1] for m in await bob.drain() if m.command == "PRIVMSG"] == ["voiced and up", "everyone"]
    assert [m.params[-1] for m in await carol.drain() if m.command == "PRIVMSG"] == ["everyone"]


async def test_nick_change_is_broadcast(connect: Connect) -> None:
    alice, bob = await two(connect)
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.drain()
    await bob.drain()
    await alice.send("NICK alice2")
    assert (await bob.expect("NICK")).params == ("alice2",)
    assert (await alice.expect("NICK")).params == ("alice2",)
    await bob.send("PRIVMSG alice2 :hi")
    await alice.expect("PRIVMSG")
    await bob.send("PRIVMSG alice :hi")
    await bob.expect("401")


async def test_user_modes(connect: Connect) -> None:
    alice, _bob = await two(connect)
    await alice.send("MODE alice")
    assert (await alice.expect("221")).params[1] == "+"
    await alice.send("MODE alice +o")
    await alice.send("MODE alice +i")
    assert (await alice.expect("MODE")).params == ("alice", "+i")
    await alice.send("MODE alice +r")
    await alice.send("MODE alice +B")
    await alice.send("MODE alice +x")
    await alice.expect("501")
    await alice.send("MODE bob +i")
    await alice.expect("502")
    await alice.send("MODE alice")
    assert (await alice.expect("221")).params[1] == "+i"
