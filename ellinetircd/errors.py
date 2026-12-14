"""Errors that command handlers raise to answer the client with a numeric reply."""

from __future__ import annotations

from ellinetircd.protocol.numerics import Numeric


class IRCError(Exception):
    """Answer the user with ``numeric`` (parameters between the nick and the text, then the text)."""

    def __init__(self, numeric: Numeric, *params: str, text: str) -> None:
        super().__init__(f"{numeric.name}: {text}")
        self.numeric = numeric
        self.params = params
        self.text = text


class Disconnect(Exception):
    """Raise from a handler to close the connection of the user that sent the command."""

    def __init__(self, reason: str = "Connection closed") -> None:
        super().__init__(reason)
        self.reason = reason


def need_more_params(command: str) -> IRCError:
    return IRCError(Numeric.ERR_NEEDMOREPARAMS, command, text="Not enough parameters")


def no_such_nick(target: str) -> IRCError:
    return IRCError(Numeric.ERR_NOSUCHNICK, target, text="No such nick/channel")


def no_such_channel(name: str) -> IRCError:
    return IRCError(Numeric.ERR_NOSUCHCHANNEL, name, text="No such channel")


def not_on_channel(name: str) -> IRCError:
    return IRCError(Numeric.ERR_NOTONCHANNEL, name, text="You're not on that channel")


def chanop_needed(name: str) -> IRCError:
    return IRCError(Numeric.ERR_CHANOPRIVSNEEDED, name, text="You're not channel operator")


def no_privileges() -> IRCError:
    return IRCError(Numeric.ERR_NOPRIVILEGES, text="Permission Denied - You're not an IRC operator")
