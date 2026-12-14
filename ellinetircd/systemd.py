"""Tell systemd (``Type=notify``) how the service is doing."""

from __future__ import annotations

import os
import socket


class Notifier:
    def __init__(self, address: str | None = None) -> None:
        address = os.environ.get("NOTIFY_SOCKET", "") if address is None else address
        self._socket: socket.socket | None = None
        if not address or not hasattr(socket, "AF_UNIX"):
            return
        if address.startswith("@"):  # abstract socket
            address = "\0" + address[1:]
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            sock.connect(address)
        except OSError:
            sock.close()
            return
        self._socket = sock

    def _send(self, payload: str) -> None:
        if self._socket is None:
            return
        try:
            self._socket.send(payload.encode())
        except OSError:
            pass

    def ready(self) -> None:
        self._send("READY=1")

    def stopping(self) -> None:
        self._send("STOPPING=1")

    def status(self, text: str) -> None:
        self._send(f"STATUS={text}")
