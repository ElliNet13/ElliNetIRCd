from __future__ import annotations

from tests.conftest import Connect


async def test_cap_ls_302_lists_values_and_cap_notify(connect: Connect) -> None:
    client = await connect()
    await client.send("CAP LS 302")
    reply = await client.expect("CAP")
    assert reply.params[1] == "LS"
    tokens = reply.params[-1].split()
    assert "sasl=PLAIN" in tokens
    for name in ("server-time", "echo-message", "message-tags", "away-notify", "multi-prefix", "extended-join"):
        assert name in tokens
    await client.send("CAP LIST")
    assert "cap-notify" in (await client.expect("CAP")).params[-1].split()


async def test_cap_ls_301_has_no_values(connect: Connect) -> None:
    client = await connect()
    await client.send("CAP LS")
    tokens = (await client.expect("CAP")).params[-1].split()
    assert "sasl" in tokens and "sasl=PLAIN" not in tokens


async def test_cap_req_all_or_nothing(connect: Connect) -> None:
    client = await connect()
    await client.send("CAP REQ :server-time bogus")
    assert (await client.expect("CAP")).params[1] == "NAK"
    await client.send("CAP REQ :server-time")
    assert (await client.expect("CAP")).params[1] == "ACK"
    await client.send("CAP REQ :-server-time")
    assert (await client.expect("CAP")).params[1] == "ACK"
    await client.send("CAP LIST")
    assert (await client.expect("CAP")).params[-1] == ""


async def test_registration_waits_for_cap_end(connect: Connect) -> None:
    client = await connect()
    await client.send("CAP LS 302")
    await client.expect("CAP")
    await client.send("NICK late")
    await client.send("USER late 0 * :Late")
    assert not await client.drain()
    await client.send("CAP END")
    assert (await client.until("001"))[-1].params[0] == "late"


async def test_server_time_tag(connect: Connect) -> None:
    alice = await connect("alice", "server-time")
    bob = await connect("bob")
    await bob.send("PRIVMSG alice :hi")
    message = await alice.expect("PRIVMSG")
    assert "time" in message.tags
    assert message.tags["time"] is not None
    assert message.tags["time"].endswith("Z")
    await alice.send("PRIVMSG bob :hi")
    assert not (await bob.expect("PRIVMSG")).tags


async def test_echo_message(connect: Connect) -> None:
    alice = await connect("alice", "echo-message")
    await alice.send("PRIVMSG alice :to myself")
    assert (await alice.expect("PRIVMSG")).params == ("alice", "to myself")
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("PRIVMSG #room :echoed")
    assert (await alice.expect("PRIVMSG")).params == ("#room", "echoed")


async def test_message_tags_are_relayed_only_to_capable_clients(connect: Connect) -> None:
    alice = await connect("alice", "message-tags")
    bob = await connect("bob", "message-tags")
    carol = await connect("carol")
    await alice.send("@+draft/reply=abc;+example/x=1 PRIVMSG bob :tagged")
    message = await bob.expect("PRIVMSG")
    assert message.tags == {"+draft/reply": "abc", "+example/x": "1"}
    await alice.send("@+draft/react=:+1: TAGMSG bob")
    assert (await bob.expect("TAGMSG")).tags == {"+draft/react": ":+1:"}
    await alice.send("@+draft/react=x TAGMSG carol")
    assert not await carol.drain()
    # clients may only send client-only tags
    await alice.send("@time=2000-01-01T00:00:00Z;notclient=1 PRIVMSG bob :spoof")
    assert not (await bob.expect("PRIVMSG")).tags


async def test_tagmsg_without_capability_is_refused(connect: Connect) -> None:
    alice = await connect("alice")
    await alice.send("TAGMSG alice")
    assert await alice.drain()  # a FAIL or an error, but never silence


async def test_away_notify(connect: Connect) -> None:
    alice = await connect("alice", "away-notify")
    bob = await connect("bob")
    for client in (alice, bob):
        await client.send("JOIN #room")
    await alice.drain()
    await bob.send("AWAY :lunch")
    away = await alice.expect("AWAY")
    assert away.params == ("lunch",)
    assert away.source is not None and away.source.startswith("bob!")
    await bob.send("AWAY")
    assert (await alice.expect("AWAY")).params == ()


async def test_extended_join_and_multi_prefix(connect: Connect) -> None:
    alice = await connect("alice", "extended-join multi-prefix userhost-in-names")
    bob = await connect("bob")
    await alice.send("JOIN #room")
    names = await alice.until("366")
    assert next(m for m in names if m.command == "353").params[-1].split()[0].startswith("@alice!")
    await alice.send("MODE #room +v alice")
    await alice.send("NAMES #room")
    entry = next(m for m in await alice.until("366") if m.command == "353").params[-1].split()[0]
    assert entry.startswith("@+alice!")

    await bob.send("JOIN #room")
    join = await alice.expect("JOIN")
    assert join.params == ("#room", "*", "Real bob")


async def test_setname(connect: Connect) -> None:
    alice = await connect("alice", "setname")
    bob = await connect("bob", "setname")
    for client in (alice, bob):
        await client.send("JOIN #room")
    await alice.drain()
    await bob.drain()
    await bob.send("SETNAME :New Name")
    assert (await alice.expect("SETNAME")).params == ("New Name",)
    await alice.send("WHOIS bob")
    assert next(m for m in await alice.until("318") if m.command == "311").params[-1] == "New Name"


async def test_invite_notify(connect: Connect) -> None:
    alice = await connect("alice")
    bob = await connect("bob", "invite-notify")
    carol = await connect("carol")
    await alice.send("JOIN #room")
    await bob.send("JOIN #room")
    await alice.send("MODE #room +o bob")
    await alice.drain()
    await bob.drain()
    await alice.send("INVITE carol #room")
    notice = await bob.expect("INVITE")
    assert notice.params == ("carol", "#room")
    assert (await carol.expect("INVITE")).params == ("carol", "#room")
