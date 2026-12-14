"""Checks for the nicknames of bots."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ellinetircd.protocol.text import fold, valid_nick

if TYPE_CHECKING:
    from ellinetircd.server import Server


def validate_bot_nick(server: Server, nick: str) -> None:
    """Raise ValueError right away (not when the bot signs on) if the nickname cannot work."""
    if not valid_nick(nick):
        raise ValueError(f"{nick!r} is not a valid nickname")
    holder = server.users.get(fold(nick))
    if holder is not None:
        raise ValueError(f"The nickname {nick!r} is already in use by {holder}")
