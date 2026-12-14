"""Channels and their members."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ellinetircd.protocol.message import Message
from ellinetircd.protocol.text import mask_matches

if TYPE_CHECKING:
    from ellinetircd.user import User

# Modes without a parameter, plugins can add more with PluginContext.add_channel_mode
FLAG_MODES = "imnst"
# i: invite only, m: moderated, n: no messages from outside, s: secret, t: only operators set the topic


@dataclass(slots=True)
class Ban:
    mask: str
    setter: str
    set_at: int = field(default_factory=lambda: int(time.time()))


@dataclass(slots=True)
class Topic:
    text: str
    setter: str
    set_at: int = field(default_factory=lambda: int(time.time()))


@dataclass(slots=True)
class Membership:
    op: bool = False
    voice: bool = False

    def prefixes(self, multi: bool) -> str:
        """``@+`` for all of them (multi-prefix), only the highest one otherwise."""
        chars = ("@" if self.op else "") + ("+" if self.voice else "")
        return chars if multi else chars[:1]


class Channel:
    def __init__(self, name: str) -> None:
        self.name = name
        self.created_at = int(time.time())
        self.topic: Topic | None = None
        self.members: dict[User, Membership] = {}
        self.flags: set[str] = {"n", "t"}
        self.key: str | None = None
        self.limit: int | None = None
        self.bans: dict[str, Ban] = {}
        self.invited: set[User] = set()

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"Channel({self.name!r}, {len(self.members)} members)"

    # -- members ---------------------------------------------------------------------------------

    def has(self, user: User) -> bool:
        return user in self.members

    def is_op(self, user: User) -> bool:
        member = self.members.get(user)
        return member is not None and member.op

    def can_speak(self, user: User) -> bool:
        member = self.members.get(user)
        if member is None:
            return "n" not in self.flags and "m" not in self.flags
        return "m" not in self.flags or member.op or member.voice

    def can_moderate(self, user: User) -> bool:
        """Channel operators, and IRC operators anywhere, may kick, ban and change modes."""
        return self.is_op(user) or user.is_oper

    def is_banned(self, user: User) -> bool:
        return any(mask_matches(ban.mask, user.source) for ban in self.bans.values())

    def visible_to(self, user: User) -> bool:
        return "s" not in self.flags or user in self.members or user.is_oper

    # -- modes -----------------------------------------------------------------------------------

    def mode_string(self, reveal_params: bool) -> str:
        """``+nt`` or ``+ntk secret`` and the like, the key and limit only for members."""
        letters = "".join(sorted(self.flags))
        params: list[str] = []
        if self.key is not None:
            letters += "k"
            if reveal_params:
                params.append(self.key)
        if self.limit is not None:
            letters += "l"
            if reveal_params:
                params.append(str(self.limit))
        return " ".join([f"+{letters}", *params])

    # -- sending ---------------------------------------------------------------------------------

    def broadcast(self, message: Message, *, exclude: User | None = None, cap: str | None = None) -> None:
        """Send ``message`` to the members, optionally only those with a capability."""
        for member in list(self.members):
            if member is exclude or (cap is not None and cap not in member.caps):
                continue
            member.send(message)
