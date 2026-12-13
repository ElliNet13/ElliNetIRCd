# Originally from aioircd
# Copyright (c) 2020 Julien Castiaux
# Original work licensed under the MIT License.
#
# Copyright (c) 2026 ElliNet13
# Modifications licensed under the GNU General Public License v3.0 or later.

__all__ = [
    'UserState', 'ConnectedState', 'PasswordState', 'RegisteredState',
    'UnidentifiedState', 'QuitState'
]

import abc
import hmac
import inspect
import logging
import re
import textwrap
import trio
import types
from typing import TYPE_CHECKING, Any, Callable, Optional, TypeVar, Union, get_args, get_origin, get_type_hints

import ellinetircd
from ellinetircd.exceptions import *
import ellinetircd.user
from ellinetircd.PluginAPI import CommandContext
import ellinetircd.plugins
from ellinetircd.utils import find_user_from_nick, normalize_mask, send_system_message
from ellinetircd.shared import usermodes

if TYPE_CHECKING:
    from ellinetircd.channel import Channel
    from ellinetircd.server import ServLocal

FuncType = TypeVar('FuncType', bound=Callable[..., Any])


logger = logging.getLogger(__name__)
# Always use fullmatch() with these, a nick like "bob!x@y" must not pass for "bob"
nick_re = re.compile(r"[a-zA-Z][a-zA-Z0-9\-_]{1,14}")  # NICKLEN=15
chan_re = re.compile(r"[&#][a-zA-Z0-9\-_]{1,49}")

def _nick_taken(nickname: str, user: "ellinetircd.user.User") -> bool:
    """ Whether another user already has this nick, nicks are case insensitive (CASEMAPPING=ascii). """
    other = find_user_from_nick(nickname, ignore_case=True)
    return other is not None and other is not user

# Channel modes that can be set with MODE: o (operator, takes a nick) and b (ban, takes a mask)
CHANNEL_MODES = "ob"
KICKLEN = 255   # longest kick reason, advertised in ISUPPORT
MAXBANS = 50    # longest ban list
MAXMODES = 4    # most mode changes handled by one MODE command

NICKSERV = "NickServ"
IDENTIFY_HELP = f"/msg {NICKSERV} IDENTIFY <password>"

type AnyState = UserState | ConnectedState | PasswordState | RegisteredState | UnidentifiedState | QuitState | None

def _is_nullable(annotation: Any) -> bool:
    """ True for Optional[X], Union[X, None], X | None (and unresolved string forms of them). """
    if annotation is None or annotation is type(None):
        return True
    if isinstance(annotation, str):  # unresolved forward reference
        return "None" in annotation or "Optional" in annotation
    if get_origin(annotation) in (Union, types.UnionType):
        return any(_is_nullable(arg) for arg in get_args(annotation))
    return False

def command(func: FuncType) -> FuncType:
    """ Denote the function can be triggered by an IRC message """
    func.command = True
    return func


class UserState(metaclass=abc.ABCMeta):
    def __init__(self, user: "ellinetircd.user.User") -> None:
        logger.debug("state of user %s changed: %s -> %s", user, user.state, self)
        self.user = user

    def __str__(self) -> str:
        return type(self).__name__[:-5]


    # inside UserState:
    async def dispatch(self, cmd: str, *params: str) -> None:
        logger.debug('Dispatch to %s: %s', cmd, params)
        meth = getattr(self, cmd, None)
        if not meth or not getattr(meth, 'command', False):
            raise ErrUnknownError(self.user, cmd, "Unknown command")

        sign = inspect.signature(meth)
        try:
            hints = get_type_hints(meth)
        except Exception:  # unresolvable forward refs etc, fall back to raw annotations
            hints = {}

        # Collect positional parameters (self is already stripped from bound methods)
        positional: list[inspect.Parameter] = []
        varargs_name: Optional[str] = None
        for p in sign.parameters.values():
            if p.kind is p.VAR_POSITIONAL:
                varargs_name = p.name
            elif p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
                positional.append(p)

        def is_optional(p: inspect.Parameter) -> bool:
            return p.default is not p.empty or _is_nullable(hints.get(p.name, p.annotation))

        # A param is only required if it, or a later one, isn't optional
        required = max((i for i, p in enumerate(positional) if not is_optional(p)), default=-1) + 1
        maximum = None if varargs_name else len(positional)

        usage = " ".join(
            [cmd]
            + [f"<{p.name}>" if i < required else f"[{p.name}]" for i, p in enumerate(positional)]
            + ([f"[{varargs_name}...]"] if varargs_name else [])
        )

        if len(params) < required:
            missing = ", ".join(p.name for p in positional[len(params):required])
            logger.debug("%s missing parameters: %s (usage: %s)", cmd, missing, usage)
            raise ErrNeedMoreParams(cmd)  # 461, the standard numeric for this

        if maximum is not None and len(params) > maximum:
            raise ErrUnknownError(
                self.user, cmd,
                f"Too many parameters: got {len(params)}, expected at most {maximum}. Usage: {usage}",
            )

        # Fill omitted Optional / "| None" params that have no default with None.
        # Params with real defaults are left alone so Python applies them.
        args: list[Optional[str]] = list(params)
        for p in positional[len(args):]:
            if p.default is not p.empty:
                break
            args.append(None)

        try:
            sign.bind(*args)
        except TypeError as exc:  # anything left over (e.g. required keyword-only params)
            raise ErrUnknownError(self.user, cmd, f"Invalid parameters ({exc}). Usage: {usage}")

        await meth(*args)

    @command
    async def PING(self, token: str) -> None:
        host = ellinetircd.servlocal.get().host
        await self.user.send(f":{host} PONG {host} {token}", log=logger.isEnabledFor(logging.DEBUG))

    @command
    async def PONG(self, token: Optional[str] = None) -> None:
        pass  # ignored


    @command
    async def USER(self, *_) -> None:
        raise ErrUnknownError(self.user, "USER", "Called while in the wrong state.")

    @command
    async def PASS(self, *_) -> None:
        raise ErrUnknownError(self.user, "PASS", "Called while in the wrong state.")

    @command
    async def NICK(self, *_) -> None:
        raise ErrUnknownError(self.user, "NICK", "Called while in the wrong state.")
    
    @command
    async def WHO(self, *_) -> None:
        raise ErrUnknownError(self.user, "WHO", "Called while in the wrong state.")
    
    @command
    async def WHOIS(self, *_) -> None:
        raise ErrUnknownError(self.user, "WHOIS", "Called while in the wrong state.")

    @command
    async def JOIN(self, *_) -> None:
        raise ErrUnknownError(self.user, "JOIN", "Called while in the wrong state.")

    @command
    async def PART(self, *_) -> None:
        raise ErrUnknownError(self.user, "PART", "Called while in the wrong state.")

    @command
    async def NAMES(self, *_) -> None:
        raise ErrUnknownError(self.user, "NAMES", "Called while in the wrong state.")

    @command
    async def LIST(self, *_) -> None:
        raise ErrUnknownError(self.user, "LIST", "Called while in the wrong state.")

    @command
    async def PRIVMSG(self, *_) -> None:
        raise ErrUnknownError(self.user, "PRIVMSG", "Called while in the wrong state.")

    @command
    async def NOTICE(self, *_) -> None:
        raise ErrUnknownError(self.user, "NOTICE", "Called while in the wrong state.")
    
    @command
    async def MODE(self, *_) -> None:
        raise ErrUnknownError(self.user, "MODE", "Called while in the wrong state.")

    @command
    async def KICK(self, *_) -> None:
        raise ErrUnknownError(self.user, "KICK", "Called while in the wrong state.")

    @command
    async def QUIT(self, reason: str = "", *, kick: bool = False) -> None:
        servlocal = ellinetircd.servlocal.get()
        if not kick:
            reason = 'Quit: ' + reason
        for chan in self.user.channels:
            chan.users.remove(self.user)
            chan.ops.discard(self.user)
            await chan.send(f":{self.user.hostmask} QUIT :{reason}")
            if not chan.users:
                servlocal.channels.pop(chan.name, None)
        self.user.channels.clear()
        self.user.state = QuitState(self.user)


class PasswordState(UserState):
    @command
    async def PASS(self, password: str) -> None:
        servlocal = ellinetircd.servlocal.get()
        key = f"ip:{self.user.host}"
        if servlocal.pass_limiter.retry_after(key) > 0:
            logger.log(ellinetircd.SECURITY, "Too many invalid passwords from %s", self.user)
            raise Disconnect("Too many wrong passwords")
        if not hmac.compare_digest(password.encode(), (servlocal.pwd or "").encode()):
            logger.log(ellinetircd.SECURITY, "Invalid password for %s", self.user)
            servlocal.pass_limiter.fail(key)
            raise ErrPasswdMismatch()

        servlocal.pass_limiter.clear(key)
        self.user.state = ConnectedState(self.user)


class ConnectedState(UserState):
    """
    The user is just connected, he must register via the NICK command
    first before going on.
    """
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.has_nick = False
        self.has_user = False
        self.cap_ended = False
        self.cap_started = False

    @command
    async def CAP(self, subcommand: str, *params: str) -> None:
        host = ellinetircd.servlocal.get().host
        subcommand = subcommand.upper()
        self.cap_started = True

        CAPS = [
            "away-notify",
            "cap-notify",
            "multi-prefix",
            "chghost",
            "echo-message",
        ]
        caps = " ".join(CAPS)

        if subcommand == 'LS':
            await self.user.send(f":{host} CAP * LS :{caps}")
        elif subcommand == 'LIST':
            await self.user.send(f":{host} CAP * LIST :{caps}")
        elif subcommand == 'REQ':
            if not params:
                raise ErrNeedMoreParams("CAP")
            requested = set(params[-1].split())

            supported = CAPS
            unknown = requested.difference(supported)

            if unknown:
                await self.user.send(
                    f":{host} CAP * NAK :{' '.join(unknown)}"
                )
            else:
                self.user.caps.update(requested)
                await self.user.send(
                    f":{host} CAP * ACK :{' '.join(requested)}"
                )
        elif subcommand == 'END':
            self.cap_ended = True
            if self.has_user and self.has_nick:
                await self.register()
        else:
            raise ErrUnknownError(self.user, "CAP", f"Unknown CAP subcommand {subcommand}.")

    @command
    async def PASS(self, password: str) -> None:
        raise ErrAlreadyRegistred()

    @command
    async def USER(self, username: str, _zero: str, _star: str, realname: str) -> None:
        self.has_user = True
        self.user.realname = realname
        if self.has_user and self.has_nick and (not self.cap_started or self.cap_ended):
            await self.register()

    @command
    async def NICK(self, nickname: str) -> None:
        servlocal = ellinetircd.servlocal.get()
        if _nick_taken(nickname, self.user):
            raise ErrNicknameInUse(nickname)
        if not nick_re.fullmatch(nickname):
            raise ErrErroneusNickname(nickname)
        if not self.user.can_use_nick(nickname):
            logger.log(ellinetircd.SECURITY, '%s tried to use nick %s', self.user, nickname)
            raise ErrErroneusNickname(nickname)

        self.user.nick = nickname
        self.has_nick = True
        if self.has_user and self.has_nick and (not self.cap_started or self.cap_ended):
            await self.register()

    async def register(self) -> None:
        servlocal = ellinetircd.servlocal.get()
        # A nick that belongs to a NickServ account is off limits until the user signs in
        if self.user.requires_identification():
            self.user.state = UnidentifiedState(self.user)
        else:
            self.user.state = RegisteredState(self.user)
        ellinetircd.update_status()
        await self.user.send(textwrap.dedent("""\
            :{host} 001 {nick} :Welcome to the Internet Relay Network {nick}
            :{host} 002 {nick} :Your host is {host}, running version {version}
            :{host} 003 {nick} :The server was created someday
            :{host} 004 {nick} ellinetircd {version} {usermodes} {chanmodes}
            :{host} 005 {nick} {cap1} :are supported by this server
            :{host} 005 {nick} {cap2} :are supported by this server
            :{host} 422 {nick} :MOTD File is missing""".format(
                host=servlocal.host,
                nick=self.user.nick,
                version=ellinetircd.__version__,
                # RPL_MYINFO (004), advertise availables modes
                usermodes="".join(usermodes),
                chanmodes=CHANNEL_MODES,
                # RPL_ISUPPORT (005), advertise server capabilities
                cap1 = "AWAYLEN=0 CASEMAPPING=ascii CHANLIMIT=# CHANMODES=b,,, CHANTYPES=# PREFIX=(o)@",
                cap2 = f"HOSTLEN=63 KICKLEN={KICKLEN} MAXLIST=b:{MAXBANS} MAXTARGETS=12 MODES={MAXMODES} NICKLEN=15 STATUSMSG=@+ TOPICLEN=0 USERLEN=15"
            )
        ).split('\n'))

        if type(self.user.state) is UnidentifiedState:
            await send_system_message(self.user, [
                f"The nickname {self.user.nick} is registered. Sign in with {IDENTIFY_HELP} to use it, or pick another nickname with /nick.",
            ])

async def _change_nick(user: "ellinetircd.user.User", nickname: str) -> None:
    """
    Change the nick of a registered user (identified or not), telling the
    channels the user is in. The user is moved to / from UnidentifiedState
    when the new nick belongs to a NickServ account they have not signed in to.
    """
    servlocal = ellinetircd.servlocal.get()

    if _nick_taken(nickname, user):
        raise ErrNicknameInUse(nickname)
    if not nick_re.fullmatch(nickname):
        raise ErrErroneusNickname(nickname)
    if not user.can_use_nick(nickname):
        logger.log(ellinetircd.SECURITY, '%s tried to use nick %s', user, nickname)
        raise ErrErroneusNickname(nickname)

    old_hostmask = user.hostmask
    async with trio.open_nursery() as nursery:
        for chan in user.channels:
            nursery.start_soon(chan.send, f":{old_hostmask} NICK {nickname}")

    user.nick = nickname

    if user.requires_identification():
        if type(user.state) is RegisteredState:
            user.state = UnidentifiedState(user)
            await send_system_message(user, [
                f"The nickname {nickname} is registered. Sign in with {IDENTIFY_HELP} to use it, or pick another nickname with /nick.",
            ])
    elif type(user.state) is UnidentifiedState:
        user.state = RegisteredState(user)
        await send_system_message(user, ["You are not using a registered nickname anymore, you can talk again."])

class RegisteredStateMeta(abc.ABCMeta):
    def __new__(mcls, name, bases, attrs):
        original_init = attrs.get("__init__")

        if original_init is not None:
            def __init__(self, user: "ellinetircd.user.User", *args, **kwargs):
                logger.debug("Init caught for %s, user=%s", name, user)

                def command_wrapper(func):
                    logger.debug("Inserting command %s for %s, user=%s", func.__name__, name, user)
                    func = command(func)
                    setattr(self, func.__name__, func)
                    return func

                context = CommandContext(command_wrapper, user)

                servlocal: "ServLocal" = ellinetircd.servlocal.get()

                if servlocal.plugins is None or []:
                    logger.debug("No plugins exist of any type to load for user %s", user)
                    original_init(self, user, *args, **kwargs)
                    return

                for plugin in servlocal.plugins:
                    logger.debug("Checking plugin %s for user %s", plugin.name, user)
                    if isinstance(plugin, ellinetircd.plugins.CommandPlugin):
                        logger.debug("Loading command plugin %s for user %s", plugin.name, user)
                        user._nursery.start_soon(plugin.load, context)
                    else:
                        logger.debug("Skipping non-command plugin %s for user %s", plugin.name, user)

                logger.debug("Command plugin loading done for %s, user=%s", name, user)

                original_init(self, user, *args, **kwargs)

            attrs["__init__"] = __init__
        else:
            raise TypeError("RegisteredStateMeta requires an __init__ method in the class.")

        return super().__new__(mcls, name, bases, attrs)


class RegisteredState(UserState, metaclass=RegisteredStateMeta):
    """
    The user sent the NICK command, he is fully registered to the server
    and may use any command.
    """

    def __init__(self, user: "ellinetircd.user.User"):
        super().__init__(user)

    @command
    async def PASS(self, password: str) -> None:
        raise ErrAlreadyRegistred()

    @command
    async def USER(self, username: str, _zero: str, _star: str, realname: str) -> None:
        raise ErrAlreadyRegistred()

    @command
    async def NICK(self, nickname: str) -> None:
        await _change_nick(self.user, nickname)

    def _can_moderate(self, chan: "Channel") -> bool:
        """ Channel operators, and IRC operators anywhere, may kick, ban and give @. """
        return self.user in chan.ops or "o" in self.user.modes

    @command
    async def JOIN(self, channels: str) -> None:
        servlocal = ellinetircd.servlocal.get()
        from ellinetircd.channel import Channel

        for channel in channels.split(','):
            if not chan_re.fullmatch(channel):
                await self.user.send(ErrNoSuchChannel.format(channel))
                continue

            # Find or create the channel, add the user in it
            chan = servlocal.channels.get(channel)
            if chan is not None and self.user in chan.users:
                continue  # already there
            if chan is not None and chan.is_banned(self.user):
                await self.user.send(ErrBannedFromChan.format(self.user.nick, channel))
                continue
            if not chan:
                chan = Channel(channel)
                servlocal.channels[chan.name] = chan
                chan.ops.add(self.user)  # whoever creates a channel runs it
                ellinetircd.update_status()
            chan.users.add(self.user)
            self.user.channels.add(chan)

            # Send JOIN response to all
            await chan.send(f":{self.user.hostmask} JOIN {channel}")

            # Send NAMES list to joiner
            await self.NAMES(channel)

    @command
    async def PART(self, channels: str, reason: Optional[str] = None) -> None:
        servlocal = ellinetircd.servlocal.get()

        for channel in channels.split(','):
            chan = servlocal.channels.get(channel)
            if not chan:
                await self.user.send(ErrNoSuchChannel.format(channel))
                continue

            if self.user not in chan.users:
                await self.user.send(ErrNotOnChannel.format(channel))
                continue

            chan.remove_user(self.user)
            if not chan.users:
                servlocal.channels.pop(chan.name)
                ellinetircd.update_status()

            if reason:
                await chan.send(f":{self.user.hostmask} PART {channel} :{reason}")
            else:
                await chan.send(f":{self.user.hostmask} PART {channel}")

    @command
    async def NAMES(self, channel: str) -> None:
        servlocal = ellinetircd.servlocal.get()
        chan = servlocal.channels.get(channel)
        host = servlocal.host
        nick = self.user.nick

        if nick is None:
            raise ValueError("User nick is None.")

        if chan:
            await self.user.send([
                f":{host} 353 {nick} = {chan} :{some_users}"
                # merged all users in a str and split it by MAXLINELEN chunks
                for some_users in textwrap.wrap(
                    ' '.join(
                        ("@" if user in chan.ops else "") + user.nick
                        for user in sorted(chan.users, key=lambda user: user.nick or "")
                    ),
                    width=ellinetircd.MAXLINELEN - len(host) - len(nick) - len(channel) - 13
                )
            ])

        await self.user.send(f":{host} 366 {nick} {channel} :End of /NAMES list.")
            
    @command
    async def LIST(self, channels: Optional[str] = None) -> None:
        servlocal = ellinetircd.servlocal.get()
        host = servlocal.host
        nick = self.user.nick

        await self.user.send([
            f":{host} 321 {nick} Channel :Users Name",
            *[
                f":{host} 322 {nick} {chan} {len(chan.users)} :"
                for chan in servlocal.channels.values()
            ],
            f":{host} 323 {nick} :End of /LIST"
        ])

    @command
    async def PRIVMSG(self, targets: str, text: str) -> None:
        servlocal = ellinetircd.servlocal.get()

        for target in targets.split(','):
            chan_or_user = (
                servlocal.channels.get(target)
                if target.startswith(('&', '#')) else
                servlocal.users.get(target)
            )

            if not chan_or_user:
                await self.user.send(ErrNoSuchNick.format(target))
                continue

            if isinstance(chan_or_user, ellinetircd.channel.Channel) and self.user not in chan_or_user.users:
                await self.user.send(ErrCannotSendToChan.format(self.user.nick, target))
                continue

            line = f":{self.user.hostmask} PRIVMSG {target} :{text}"

            await chan_or_user.send(line, skipusers={self.user})

            if "echo-message" in self.user.caps:
                await self.user.send(line)

    @command
    async def NOTICE(self, targets: str, text: str) -> None:
        servlocal = ellinetircd.servlocal.get()

        for target in targets.split(','):
            chan_or_user = (
                servlocal.channels.get(target)
                if target.startswith(('&', '#')) else
                servlocal.users.get(target)
            )

            if not chan_or_user:
                continue

            if isinstance(chan_or_user, ellinetircd.channel.Channel) and self.user not in chan_or_user.users:
                continue  # no external messages, and NOTICEs never get error replies

            line = f":{self.user.hostmask} NOTICE {target} :{text}"

            await chan_or_user.send(line, skipusers={self.user})

            if "echo-message" in self.user.caps:
                await self.user.send(line)

    @command
    async def WHO(self, target: str = "*") -> None:
        servlocal = ellinetircd.servlocal.get()
        host = servlocal.host
        requester = self.user.nick
    
        def match(user: "ellinetircd.user.User", target: str) -> bool:
            if user.nick is None:
                raise ValueError("User nick is None.")
            if target == "*" or target == "":
                return True
            if target.startswith("#"):
                return user in servlocal.channels.get(target, set()).users
            return target.lower() in user.nick.lower()
    
        users = set()
    
        # Channel WHO
        if target.startswith("#"):
            chan = servlocal.channels.get(target)
            if chan:
                users = chan.users
    
        # Global / nick WHO
        else:
            for chan in servlocal.channels.values():
                users.update(chan.users)
    
            users = [u for u in users if target == "*" or target.lower() in u.nick.lower()]
    
        # Send WHO replies
        for user in users:
            await self.user.send(
                f":{host} 352 {requester} "
                f"{target} "
                f"~{user.nick} "
                f"{user.host} "
                f"{host} "
                f"{user.nick} "
                f"H :0 {user.realname}"
            )
    
        # End of WHO list
        await self.user.send(
            f":{host} 315 {requester} {target} :End of /WHO list."
        )

    @command
    async def WHOIS(self, target: str, _: Optional[str]) -> None:
        servlocal = ellinetircd.servlocal.get()
        host = servlocal.host
        requester = self.user.nick

        user = servlocal.users.get(target)
        if not user:
            raise ErrNoSuchNick(target)

        await self.user.send(
            f":{host} 311 {requester} {target} ~{user.nick} {user.host} {host} :{user.realname}"
        )
        await self.user.send(
            f":{host} 312 {requester} {target} {host} :ellinetircd"
        )

        channels = ' '.join(sorted(chan.name for chan in user.channels))
        if channels:
            await self.user.send(
                f":{host} 319 {requester} {target} :{channels}"
            )

        await self.user.send(
            f":{host} 318 {requester} {target} :End of /WHOIS list."
        )

    @command
    async def MODE(self, target: Optional[str] = None, modes: Optional[str] = None, *params: str) -> None:
        servlocal = ellinetircd.servlocal.get()
        host = servlocal.host
        nick = self.user.nick

        # User MODE query
        if not target:
            modes = ''.join(sorted(self.user.modes))
            await self.user.send(
                f":{host} 221 {nick} +{modes}"
            )
            return

        # User MODE
        user = find_user_from_nick(target)

        if user:
            # MODE <nick> - query modes
            if not modes:
                modes = ''.join(sorted(user.modes))
                await self.user.send(
                    f":{host} 221 {nick} +{modes}"
                )
                return

            # Only IRC operators can change modes
            if "o" not in self.user.modes:
                await self.user.send(
                    f":{host} 481 {nick} :Permission Denied- You're not an IRC operator"
                )
                return

            mode_string = modes
            adding = True
            changed = []

            for mode in mode_string:
                if mode == '+':
                    adding = True
                    continue

                if mode == '-':
                    adding = False
                    continue

                if mode == "o" and "B" in user.modes and not adding:
                    # Bots cannot be demoted
                    await self.user.send(
                        f":{host} 481 {nick} :Permission Denied- Bots cannot be demoted"
                    )
                    continue

                # Ignore unknown modes for now
                if mode not in usermodes:
                    await self.user.send(
                        f":{host} 472 {nick} {mode} :is unknown mode char to me"
                    )
                    continue

                if adding:
                    if mode not in user.modes:
                        user.modes.add(mode)
                        changed.append(f"+{mode}")
                else:
                    if mode in user.modes:
                        user.modes.remove(mode)
                        changed.append(f"-{mode}")

            if changed:
                await self.user.send(
                    f":{self.user.nick}!{self.user.nick}@{self.user.host} "
                    f"MODE {target} {''.join(changed)}"
                )

            return

        # Channel MODE
        if target.startswith("#") or target.startswith("&"):
            chan = servlocal.channels.get(target)
            if chan is None:
                await self.user.send(
                    ErrNoSuchChannel.format(target)
                )
                return

            if modes:
                await self._channel_mode(chan, modes, params)
                return

            await self.user.send(
                f":{host} 324 {nick} {target} +nt"
            )
            await self.user.send(
                f":{host} 329 {nick} {target} 0"
            )
            return

        # Unknown target
        await self.user.send(
            ErrNoSuchNick.format(target)
        )

    async def _channel_mode(self, chan: "Channel", modes: str, params: tuple[str, ...]) -> None:
        """
        Handle ``MODE <channel> <modes> [params...]``: ``+o/-o <nick>`` gives
        or takes channel operator, ``+b/-b <mask>`` edits the ban list and
        ``b`` alone (or ``+b``) lists it.
        """
        from ellinetircd.channel import Ban

        servlocal = ellinetircd.servlocal.get()
        host = servlocal.host
        me = self.user.nick
        remaining = list(params)
        adding = True
        applied: list[tuple[str, str, str]] = []  # (sign, mode, argument)
        list_bans = False
        handled = 0

        for mode in modes:
            if mode in "+-":
                adding = mode == "+"
                continue

            if mode not in CHANNEL_MODES:
                await self.user.send(f":{host} 472 {me} {mode} :is unknown mode char to me")
                continue

            if mode == "b" and not remaining:
                list_bans = list_bans or adding  # "MODE #chan b" asks for the ban list
                continue
            if not remaining:
                await self.user.send(ErrNeedMoreParams.format("MODE"))
                continue
            argument = remaining.pop(0)

            if not self._can_moderate(chan):
                raise ErrChanOPrivsNeeded(me, chan.name)
            if handled >= MAXMODES:
                continue
            handled += 1

            if mode == "o":
                target = servlocal.users.get(argument)
                if target is None:
                    await self.user.send(ErrNoSuchNick.format(argument))
                elif target not in chan.users:
                    await self.user.send(ErrUserNotInChannel.format(me, argument, chan.name))
                elif adding and target not in chan.ops:
                    chan.ops.add(target)
                    applied.append(("+", "o", argument))
                elif not adding and target in chan.ops:
                    chan.ops.discard(target)
                    applied.append(("-", "o", argument))
            else:
                mask = normalize_mask(argument)
                if adding:
                    if mask.lower() in chan.bans:
                        continue
                    if len(chan.bans) >= MAXBANS:
                        await self.user.send(ErrBanListFull.format(me, chan.name, mask))
                        continue
                    chan.bans[mask.lower()] = Ban(mask, self.user.hostmask)
                    applied.append(("+", "b", mask))
                elif chan.bans.pop(mask.lower(), None) is not None:
                    applied.append(("-", "b", mask))

        if applied:
            changes = ""
            last_sign = ""
            for sign, mode, _ in applied:
                if sign != last_sign:
                    changes += sign
                    last_sign = sign
                changes += mode
            arguments = " ".join(argument for _, _, argument in applied)
            await chan.send(f":{self.user.hostmask} MODE {chan.name} {changes} {arguments}")

        if list_bans:
            await self.user.send([
                *[
                    f":{host} 367 {me} {chan.name} {ban.mask} {ban.setter} {ban.set_at}"
                    for ban in chan.bans.values()
                ],
                f":{host} 368 {me} {chan.name} :End of channel ban list",
            ])

    @command
    async def KICK(self, channel: str, targets: str, reason: Optional[str] = None) -> None:
        servlocal = ellinetircd.servlocal.get()
        me = self.user.nick

        chan = servlocal.channels.get(channel)
        if chan is None:
            raise ErrNoSuchChannel(channel)
        if not self._can_moderate(chan):
            if self.user not in chan.users:
                raise ErrNotOnChannel(channel)
            raise ErrChanOPrivsNeeded(me, channel)

        reason = (reason or me or "")[:KICKLEN]
        for nick in targets.split(','):
            victim = servlocal.users.get(nick)
            if victim is None or victim not in chan.users:
                await self.user.send(ErrUserNotInChannel.format(me, nick, channel))
                continue

            # The kicked user is told too, so tell the channel before dropping them
            await chan.send(f":{self.user.hostmask} KICK {channel} {nick} :{reason}")
            chan.remove_user(victim)

        if not chan.users:
            servlocal.channels.pop(chan.name, None)
            ellinetircd.update_status()


class UnidentifiedState(UserState):
    """
    The user is registered to the server with a nickname that belongs to a
    NickServ account, but did not sign in to it yet.

    Until they do (``/msg NickServ IDENTIFY <password>``) or switch to another
    nickname, they can only talk to NickServ, change nick, ping and quit.
    """

    @command
    async def NICK(self, nickname: str) -> None:
        await _change_nick(self.user, nickname)

    @command
    async def PRIVMSG(self, targets: str, text: str) -> None:
        servlocal = ellinetircd.servlocal.get()

        for target in targets.split(','):
            if target != NICKSERV:
                raise ErrUnknownError(self.user, "PRIVMSG", f"You must sign in first, only {NICKSERV} can be messaged: {IDENTIFY_HELP}")

            nickserv = servlocal.users.get(NICKSERV)
            if nickserv is None:
                await self.user.send(ErrNoSuchNick.format(target))
                continue

            line = f":{self.user.hostmask} PRIVMSG {target} :{text}"
            await nickserv.send(line)

            if "echo-message" in self.user.caps:
                await self.user.send(line)


def _deny_until_identified(cmd: str) -> Callable[..., Any]:
    @command
    async def denied(self: UnidentifiedState, *_: str) -> None:
        raise ErrUnknownError(self.user, cmd, f"You must sign in to your nickname first: {IDENTIFY_HELP}")
    denied.__name__ = cmd
    return denied

for _cmd in ("JOIN", "PART", "NAMES", "LIST", "WHO", "WHOIS", "NOTICE", "MODE", "KICK"):
    setattr(UnidentifiedState, _cmd, _deny_until_identified(_cmd))


class QuitState(UserState):
    """ The user sent the QUIT command, no more message should be processed """
    def __init__(self, user: "ellinetircd.user.User") -> None:
        super().__init__(user)
        user.nick = None
        ellinetircd.update_status()

    @command
    async def PING(self, server1: Optional[str] = None, server2: Optional[str] = None) -> None:
        raise ErrUnknownError(self.user, "PING", "Called while in the wrong state.")

    @command
    async def PONG(self, server1: Optional[str] = None, server2: Optional[str] = None) -> None:
        raise ErrUnknownError(self.user, "PONG", "Called while in the wrong state.")

    @command
    async def QUIT(self, reason: str = "", *, kick: bool = False) -> None:
        raise ErrUnknownError(self.user, "QUIT", "Called while in the wrong state.")
