"""Connecting: CAP, PASS, NICK, USER, AUTHENTICATE, QUIT, PING and PONG."""

from __future__ import annotations

import base64
import binascii
import hmac
import logging

import ellinetircd
from ellinetircd.commands.registry import ANYTIME, REGISTERING, CommandCall, builtin
from ellinetircd.errors import Disconnect, IRCError
from ellinetircd.protocol.message import Message, chunk_words
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import clean_username, fold
from ellinetircd.user import SaslState

logger = logging.getLogger(__name__)

SASL_CHUNK = 400


@builtin.command("CAP", min_params=1, phases=ANYTIME)
async def cap(call: CommandCall) -> None:
    user, server = call.user, call.server
    capabilities = server.capabilities
    subcommand = call.param(0).upper()

    if subcommand == "LS":
        version = int(call.param(1)) if call.param(1).isdigit() else 301
        user.cap_version = max(user.cap_version, version)
        if version >= 302:
            user.caps.add("cap-notify")  # asking for LS 302 turns it on by itself
        if not user.registered:
            user.cap_negotiating = True
        lines = chunk_words(capabilities.tokens(with_values=version >= 302), 400)
        for index, line in enumerate(lines):
            more = ["*"] if index < len(lines) - 1 else []
            user.send(Message("CAP", (user.target, "LS", *more, line), server.name))

    elif subcommand == "LIST":
        for line in chunk_words(sorted(user.caps), 400) or [""]:
            user.send(Message("CAP", (user.target, "LIST", line), server.name))

    elif subcommand == "REQ":
        if not user.registered:
            user.cap_negotiating = True
        requested = call.param(1)
        wanted = set(user.caps)
        valid = bool(requested.split())
        for token in requested.split():
            name = token.removeprefix("-")
            if name not in capabilities:
                valid = False
            elif token.startswith("-"):
                wanted.discard(name)
            else:
                wanted.add(name)
        if valid:
            user.caps = wanted
            user.send(Message("CAP", (user.target, "ACK", requested), server.name))
        else:
            user.send(Message("CAP", (user.target, "NAK", requested), server.name))

    elif subcommand == "END":
        user.cap_negotiating = False
        await server.try_register(user)

    else:
        raise IRCError(Numeric.ERR_INVALIDCAPCMD, subcommand, text="Invalid CAP command")


@builtin.command("PASS", min_params=1, phases=REGISTERING)
def password(call: CommandCall) -> None:
    server, user = call.server, call.user
    key = f"ip:{user.host}"
    if server.pass_limiter.retry_after(key) > 0:
        logger.log(ellinetircd.SECURITY, "Too many invalid passwords from %s", user)
        raise Disconnect("Too many wrong passwords")
    expected = server.config.password
    if expected is None:
        return
    if hmac.compare_digest(call.param(0).encode(), expected.encode()):
        server.pass_limiter.clear(key)
        user.password_ok = True
        return
    logger.log(ellinetircd.SECURITY, "Invalid password for %s", user)
    server.pass_limiter.fail(key)
    raise IRCError(Numeric.ERR_PASSWDMISMATCH, text="Password incorrect")


@builtin.command("NICK", phases=ANYTIME)
async def nick(call: CommandCall) -> None:
    user, server = call.user, call.server
    if not call.params or not call.param(0):
        raise IRCError(Numeric.ERR_NONICKNAMEGIVEN, text="No nickname given")
    new_nick = call.param(0)
    if user.registered:
        if new_nick != user.nick:
            await server.change_nick(user, new_nick)
        return
    server.set_nick(user, new_nick)
    await server.try_register(user)


@builtin.command("USER", min_params=4, phases=REGISTERING)
async def user_command(call: CommandCall) -> None:
    user = call.user
    user.ident = "~" + clean_username(call.param(0))
    user.realname = call.param(3)[:150]
    user.has_user = True
    await call.server.try_register(user)


@builtin.command("QUIT", phases=ANYTIME)
def quit_command(call: CommandCall) -> None:
    user = call.user
    reason = call.param(0)[: call.server.config.kick_length]
    user.quit_reason = f"Quit: {reason}" if reason else "Quit"
    user.disconnect(user.quit_reason)


@builtin.command("PING", min_params=1, phases=ANYTIME)
def ping(call: CommandCall) -> None:
    call.user.send(Message("PONG", (call.server.name, call.params[-1]), call.server.name))


@builtin.command("PONG", phases=ANYTIME)
def pong(call: CommandCall) -> None:
    pass  # answering is what keeps the connection alive, this was noted on arrival


@builtin.command("AUTHENTICATE", min_params=1, phases=ANYTIME)
async def authenticate(call: CommandCall) -> None:
    """SASL PLAIN, so clients can sign in to their account before they register."""
    user, server = call.user, call.server
    if "sasl" not in user.caps:
        raise IRCError(Numeric.ERR_UNKNOWNCOMMAND, "AUTHENTICATE", text="Unknown command")
    data = call.param(0)

    if data == "*":
        user.sasl = None
        user.numeric(Numeric.ERR_SASLABORTED, text="SASL authentication aborted")
        return

    if user.sasl is None:
        if user.account is not None:
            user.numeric(Numeric.ERR_SASLALREADY, text="You have already authenticated")
        elif data.upper() != "PLAIN":
            user.numeric(Numeric.RPL_SASLMECHS, "PLAIN", text="are available SASL mechanisms")
            user.numeric(Numeric.ERR_SASLFAIL, text="SASL authentication failed")
        else:
            user.sasl = SaslState("PLAIN")
            user.send(Message("AUTHENTICATE", ("+",)))
        return

    if len(data) > SASL_CHUNK:
        user.sasl = None
        user.numeric(Numeric.ERR_SASLTOOLONG, text="SASL message too long")
        return
    if data != "+":
        user.sasl.data += data
    if len(data) == SASL_CHUNK:
        return  # the rest comes in the next message
    payload, user.sasl = user.sasl.data, None

    try:
        authzid, authcid, secret = (
            part.decode("utf-8") for part in base64.b64decode(payload, validate=True).split(b"\0")
        )
    except (binascii.Error, ValueError):
        user.numeric(Numeric.ERR_SASLFAIL, text="SASL authentication failed")
        return
    if authzid and fold(authzid) != fold(authcid):
        user.numeric(Numeric.ERR_SASLFAIL, text="SASL authentication failed")
        return

    result = await server.check_credentials(user, authcid, secret)
    if result.account is None:
        text = (
            f"Too many wrong passwords, try again in {int(result.retry_after)} seconds."
            if result.failure == "locked"
            else "SASL authentication failed"
        )
        user.numeric(Numeric.ERR_SASLFAIL, text=text)
        return

    await server.identify(user, result.account)
    user.numeric(Numeric.RPL_LOGGEDIN, user.source, result.account, text=f"You are now logged in as {result.account}")
    user.numeric(Numeric.RPL_SASLSUCCESS, text="SASL authentication successful")
