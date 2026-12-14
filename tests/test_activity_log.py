from __future__ import annotations

import logging

import pytest

from tests.conftest import Connect


async def test_activity_is_logged_without_message_contents(connect: Connect, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="ellinetircd")
    alice = await connect("alice")
    await alice.send("JOIN #room")
    await alice.until("366")
    await alice.send("PRIVMSG #room :a very secret sentence")
    await alice.send("PART #room :bye")
    await alice.expect("PART")
    await alice.send("QUIT :done")
    assert await alice.closed()

    lines = [record.getMessage() for record in caplog.records if record.name == "ellinetircd.activity"]
    assert any("alice!" in line and "signed on" in line for line in lines)
    assert any("Channel #room created" in line for line in lines)
    assert any("alice joined #room" in line for line in lines)
    assert any("alice left #room (bye)" in line for line in lines)
    assert any("quit (Quit: done)" in line for line in lines)
    assert not any("secret sentence" in record.getMessage() for record in caplog.records)
