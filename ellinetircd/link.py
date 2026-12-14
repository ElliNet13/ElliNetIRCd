"""
Links carry messages between the server and one user.

A link never blocks the sender: messages are queued and a writer task drains the queue, so
a slow client cannot stall a whole channel. A client whose queue overflows is disconnected.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Protocol

import trio

import ellinetircd
from ellinetircd.protocol.message import MAX_LINE_BYTES, Message
from ellinetircd.protocol.text import redact_secrets

logger = logging.getLogger(__name__)

READ_SIZE = 16384


class Link(Protocol):
    peer_ip: str
    peer_port: int
    secure: bool

    def send(self, message: Message) -> None:
        """Queue a message for the user, never blocks."""

    def close_soon(self) -> None:
        """Close once everything queued has been delivered."""

    def abort(self) -> None:
        """Close right now, dropping what is queued."""


@dataclass(slots=True)
class TooLong:
    """Yielded by :meth:`StreamLink.lines` in place of a line that did not fit."""


class StreamLink:
    """A user connected through a socket (plain or TLS)."""

    def __init__(
        self,
        stream: trio.abc.HalfCloseableStream,
        peer: tuple[str, int],
        secure: bool,
        queue_lines: int,
        write_timeout: float,
    ) -> None:
        self._stream = stream
        self.peer_ip, self.peer_port = peer
        self.secure = secure
        self._write_timeout = write_timeout
        self._send_channel, self._receive_channel = trio.open_memory_channel[bytes](queue_lines)
        self.name = f"{self.peer_ip}:{self.peer_port}"
        self.on_overflow: Callable[[], None] = lambda: None
        self._abort: Callable[[], None] = lambda: None
        self._overflowed = False

    def bind(self, abort: Callable[[], None], on_overflow: Callable[[], None]) -> None:
        self._abort = abort
        self.on_overflow = on_overflow

    def send(self, message: Message) -> None:
        if self._overflowed:
            return
        logger.log(ellinetircd.IO, "send to %s: %s", self.name, redact_secrets(message.serialize()))
        data = f"{message.serialize()}\r\n".encode()
        try:
            self._send_channel.send_nowait(data)
        except trio.WouldBlock:
            self._overflowed = True
            self.on_overflow()
        except (trio.ClosedResourceError, trio.BrokenResourceError):
            pass  # closing

    def close_soon(self) -> None:
        self._send_channel.close()

    def abort(self) -> None:
        self._abort()

    async def run_writer(self) -> None:
        """Send what is queued until the link is closed, then stop the connection."""
        try:
            async for data in self._receive_channel:
                with trio.move_on_after(self._write_timeout) as scope:
                    await self._stream.send_all(data)
                if scope.cancelled_caught:
                    logger.info("Write timeout for %s", self.name)
                    break
        except (trio.BrokenResourceError, trio.ClosedResourceError, OSError) as exc:
            logger.debug("Write failed for %s: %r", self.name, exc)
        self._abort()

    async def lines(self) -> AsyncIterator[bytes | TooLong]:
        """
        Yield each received line (without its line ending). A line longer than the protocol
        allows is replaced by :class:`TooLong`, whatever it said is discarded.
        """
        buffer = bytearray()
        discarding = False
        while True:
            try:
                data = await self._stream.receive_some(READ_SIZE)
            except (trio.BrokenResourceError, trio.ClosedResourceError, OSError) as exc:
                logger.debug("Read failed for %s: %r", self.name, exc)
                return
            if not data:
                return
            buffer += data
            while True:
                end = buffer.find(b"\n")
                if end < 0:
                    break
                raw = bytes(buffer[:end])
                del buffer[: end + 1]
                if discarding:
                    discarding = False
                    continue
                yield TooLong() if len(raw) > MAX_LINE_BYTES else raw.removesuffix(b"\r")
            if len(buffer) > MAX_LINE_BYTES:
                if not discarding:
                    yield TooLong()
                discarding = True
                buffer.clear()


class LocalLink:
    """A link with no socket: the user is a bot living inside the server."""

    peer_ip = "127.0.0.1"
    peer_port = 0
    secure = False

    def __init__(self, queue_lines: int = 1024) -> None:
        self.send_channel, self.inbox = trio.open_memory_channel[Message](queue_lines)

    def send(self, message: Message) -> None:
        try:
            self.send_channel.send_nowait(message)
        except trio.WouldBlock:
            logger.warning("A bot is not reading its messages, dropping one")
        except (trio.ClosedResourceError, trio.BrokenResourceError):
            pass

    def close_soon(self) -> None:
        self.send_channel.close()

    def abort(self) -> None:
        self.send_channel.close()
