# Originally from aioircd
# Copyright (c) 2020 Julien Castiaux
# Original work licensed under the MIT License.
#
# Copyright (c) 2026 ElliNet13
# Modifications licensed under the GNU General Public License v3.0 or later.

import logging
import time
import trio
from dataclasses import dataclass, field
from functools import partial
from typing import Dict, List, Optional, Set, Union

import ellinetircd
import ellinetircd.user
from ellinetircd.utils import mask_matches

logger = logging.getLogger(__name__)


@dataclass
class Ban:
    """ An entry of a channel ban list (channel mode ``+b``). """
    mask: str
    setter: str
    set_at: int = field(default_factory=lambda: int(time.time()))


class Channel:
    """
    The Channel class represents a chat room.

    Attributes:
        name: str
            the channel name.
        users: Set[User]
            a set of user who is subscribe to the channel.
        ops: Set[User]
            the subset of ``users`` that are channel operators (``@``).
        bans: Dict[str, Ban]
            the ban list, indexed by the lowercased ban mask.
    """

    def __init__(self, name: str) -> None:
        """
        Parameters:
            name: str
                the channel name.
        """
        self._name = name
        self.users: Set["ellinetircd.user.User"] = set()
        self.ops: Set["ellinetircd.user.User"] = set()
        self.bans: Dict[str, Ban] = {}

    def __str__(self) -> str:
        """
        We represents the channel object by his name.

        Return: str
            the name of the channel.
        """
        return self._name

    @property
    def name(self) -> str:
        """
        Getter for private attributes channel name.

        Returns: str 
            the name of the channel.
        """
        return self._name

    def remove_user(self, user: "ellinetircd.user.User") -> None:
        """ Drop ``user`` from the channel, along with its operator status. """
        self.users.discard(user)
        self.ops.discard(user)
        user.channels.discard(self)

    def is_banned(self, user: "ellinetircd.user.User") -> bool:
        """ Whether the hostmask of ``user`` matches a mask of the ban list. """
        return any(mask_matches(ban.mask, user.hostmask) for ban in self.bans.values())

    def _log_messages(self, messages: List[str]) -> None:
        """
        Log all messages sent to a client.
        
        Parameters: List[str]
            A list of messages send to the client.
        """
        for message in messages:
            logger.log(ellinetircd.IO, "send to %s: %s", self, message)

    async def send(
        self,
        messages: Union[str, List[str]],
        skipusers: Optional[Set["ellinetircd.user.User"]] = None,
    ) -> None:
        """"
        Send many messages to each user subscribed to this channel.
        
        Parameters:
            messages: Union[str, List[str]]
                Messages to send to the users.
            skipusers: Set[User]
                A set of users to skip sending messages to.
        """
        if isinstance(messages, str):
            messages = [messages]

        async with trio.open_nursery() as nursery:
            self._log_messages(messages)
            for user in self.users.difference(skipusers or set()):
                nursery.start_soon(partial(
                    user.send,
                    messages,
                    log=logger.isEnabledFor(logging.DEBUG)
                ))
