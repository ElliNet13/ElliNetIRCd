from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import pytest
import trio

from ellinetircd.config import Config
from ellinetircd.protocol.message import Message, parse
from ellinetircd.server import Server

TIMEOUT = 3


class Client:
    """A bare IRC client for the tests: sends lines, reads messages."""

    def __init__(self, stream: trio.SocketStream | trio.SSLStream[trio.SocketStream]) -> None:
        self.stream = stream
        self.buffer = b""
        self.nick: str | None = None

    async def send(self, line: str) -> None:
        await self.stream.send_all(f"{line}\r\n".encode())

    async def recv(self, timeout: float = TIMEOUT) -> Message:
        with trio.fail_after(timeout):
            while b"\n" not in self.buffer:
                data = await self.stream.receive_some(4096)
                if not data:
                    raise EOFError("connection closed")
                self.buffer += data
        line, _, self.buffer = self.buffer.partition(b"\n")
        return parse(line.rstrip(b"\r").decode())

    async def until(self, *commands: str, timeout: float = TIMEOUT) -> list[Message]:
        """Read messages up to and including the first one with one of these commands (or numerics)."""
        seen: list[Message] = []
        while True:
            message = await self.recv(timeout)
            seen.append(message)
            if message.command in commands:
                return seen

    async def expect(self, command: str, timeout: float = TIMEOUT) -> Message:
        return (await self.until(command, timeout=timeout))[-1]

    async def drain(self, wait: float = 0.15) -> list[Message]:
        """Everything that arrives in the next moment."""
        seen: list[Message] = []
        while True:
            try:
                seen.append(await self.recv(wait))
            except trio.TooSlowError:
                return seen

    async def closed(self, timeout: float = TIMEOUT) -> bool:
        """Whether the server closes the connection (reads until it does)."""
        try:
            with trio.fail_after(timeout):
                while await self.stream.receive_some(4096):
                    pass
        except trio.TooSlowError:
            return False
        except (trio.BrokenResourceError, trio.ClosedResourceError):
            pass
        return True

    async def register(self, nick: str, caps: str = "", password: str | None = None) -> list[Message]:
        """Connect the way clients do, returns what the server sent up to the end of the MOTD."""
        self.nick = nick
        if caps:
            await self.send("CAP LS 302")
            await self.expect("CAP")
            await self.send(f"CAP REQ :{caps}")
            await self.expect("CAP")
            await self.send("CAP END")
        if password is not None:
            await self.send(f"PASS {password}")
        await self.send(f"NICK {nick}")
        await self.send(f"USER {nick} 0 * :Real {nick}")
        return await self.until("376", "422")

    async def aclose(self) -> None:
        await self.stream.aclose()


type Connect = Callable[..., Awaitable[Client]]


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        host="irc.test",
        network="TestNet",
        addr="127.0.0.1",
        port=0,
        accounts_db=tmp_path / "accounts.db",
        opers_file=tmp_path / "opers.yaml",
        motd_file=tmp_path / "motd.txt",
        data_dir=tmp_path,
        plugin_dirs=[],
        flood_burst=200,
        auth_max_failures=3,
    )


@pytest.fixture
async def server(config: Config, nursery: trio.Nursery) -> AsyncIterator[Server]:
    instance = Server(config)
    await nursery.start(instance.serve)
    yield instance
    await instance.shutdown()
    instance.accounts.close()


@pytest.fixture
async def connect(server: Server) -> AsyncIterator[Connect]:
    clients: list[Client] = []

    async def make(nick: str | None = None, caps: str = "", password: str | None = None) -> Client:
        stream = await trio.open_tcp_stream("127.0.0.1", server.ports[0])
        client = Client(stream)
        clients.append(client)
        if nick is not None:
            await client.register(nick, caps, password)
        return client

    yield make
    for client in clients:
        await client.aclose()
