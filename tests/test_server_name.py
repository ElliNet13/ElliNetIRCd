from __future__ import annotations

import pytest

from ellinetircd.config import Config
from tests.conftest import Connect


@pytest.fixture
def config(config: Config) -> Config:
    config.host = "my-pc"  # a plain hostname, which is what the server uses when nothing is configured
    return config


async def test_a_plain_hostname_still_gives_the_server_a_dotted_name(connect: Connect) -> None:
    # Clients show a sender without a dot as a person: a private window from "my-pc"
    client = await connect()
    messages = await client.register("alice")
    assert {message.source for message in messages if message.command in ("001", "002", "004")} == {"my-pc.local"}
    await client.send("NOSUCHCOMMAND")
    assert (await client.expect("421")).source == "my-pc.local"
    await client.send("PRIVMSG NickServ :REGISTER hunter22")
    await client.until("NOTICE")
    await client.send("AWAY :x")
    assert (await client.expect("306")).source == "my-pc.local"
