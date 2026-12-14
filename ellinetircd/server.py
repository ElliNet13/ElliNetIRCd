"""The server: owns the state, accepts connections and dispatches what clients send."""

from __future__ import annotations

import functools
import inspect
import logging
import math
import signal
import ssl
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import trio
import yaml

import ellinetircd
from ellinetircd import activity
from ellinetircd.accounts import AccountStore
from ellinetircd.capabilities import Capabilities
from ellinetircd.channel import FLAG_MODES, Channel
from ellinetircd.commands import builtin_commands
from ellinetircd.commands.registry import CommandCall, CommandRegistry
from ellinetircd.config import Config, server_name
from ellinetircd.constants import IDENTIFY_HELP, MAX_MODES, MAX_TARGETS
from ellinetircd.errors import Disconnect, IRCError
from ellinetircd.events import (
    ChannelDestroyed,
    CommandReceived,
    EventBus,
    NickChanged,
    Rehashed,
    ServerStarted,
    ServerStopping,
    UserConnected,
    UserIdentified,
    UserQuit,
    UserRegistered,
)
from ellinetircd.link import StreamLink, TooLong
from ellinetircd.plugins.manager import PluginManager
from ellinetircd.protocol.message import MAX_BODY_BYTES, MAX_TAGS_BYTES, Message, ParseError, chunk_words, parse
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.protocol.text import fold, redact_secrets, valid_nick
from ellinetircd.ratelimit import FailureLimiter, TokenBucket
from ellinetircd.systemd import Notifier
from ellinetircd.user import Bot, Phase, User

logger = logging.getLogger(__name__)

DEFAULT_RESERVED_NICKS = ("anonymous", "ChanServ", "NickServ", "OperServ", "MemoServ", "HostServ", "BotServ")


@dataclass(slots=True)
class AuthResult:
    """Outcome of :meth:`Server.check_credentials`."""

    account: str | None = None  # the canonical account name when the password was right
    failure: str | None = None  # "locked", "no_account" or "wrong_password"
    retry_after: float = 0.0

    @property
    def ok(self) -> bool:
        return self.account is not None


class Server:
    def __init__(self, config: Config, accounts: AccountStore | None = None) -> None:
        self.config = config
        self.name = server_name(config.host)
        self.network = config.network
        self.created_at = datetime.now(UTC)

        self.users: dict[str, User] = {}  # by folded nick, includes users still registering
        self.channels: dict[str, Channel] = {}  # by folded name
        self.connections: set[User] = set()

        self.commands: CommandRegistry = builtin_commands().copy()
        self.events = EventBus()
        activity.attach(self)
        self.capabilities = Capabilities(self._announce_capability)
        self.accounts = accounts or AccountStore(config.accounts_db)
        self.plugins = PluginManager(self)
        self.services: dict[str, object] = {}  # shared between plugins, see PluginContext.provide

        self.pass_limiter = FailureLimiter(config.auth_max_failures, config.auth_lockout)
        self.auth_limiter = FailureLimiter(config.auth_max_failures, config.auth_lockout)

        self.channel_flag_modes: dict[str, str] = {
            "i": "invite only",
            "m": "moderated",
            "n": "no messages from outside",
            "s": "secret",
            "t": "only operators change the topic",
        }
        assert set(self.channel_flag_modes) == set(FLAG_MODES)
        self.user_modes: dict[str, str] = {
            "B": "bot",
            "i": "invisible",
            "o": "IRC operator",
            "r": "signed in to the account of the nick",
        }
        self.self_settable_user_modes: set[str] = {"i"}
        self.extra_isupport: dict[str, str | None] = {}
        self.reserved_nicks: set[str] = {fold(nick) for nick in DEFAULT_RESERVED_NICKS}
        self.opers: set[str] = set()
        self.motd: list[str] | None = None
        self.notifier = Notifier()
        self.ports: list[int] = []
        self.tls_ports: list[int] = []
        self._nursery: trio.Nursery | None = None
        self._stopping = False
        self.reload_files()

    # -- lookups ---------------------------------------------------------------------------------

    def find_user(self, nick: str) -> User | None:
        user = self.users.get(fold(nick))
        return user if user is not None and user.registered else None

    def find_channel(self, name: str) -> Channel | None:
        return self.channels.get(fold(name))

    @property
    def registered_users(self) -> list[User]:
        return [user for user in self.users.values() if user.registered]

    # -- configuration files ---------------------------------------------------------------------

    def reload_files(self) -> None:
        """Read the opers and MOTD files again."""
        self.opers = set()
        try:
            with self.config.opers_file.open(encoding="utf-8") as handle:
                data = yaml.safe_load(handle)
            if isinstance(data, dict):
                self.opers = {fold(str(nick)) for nick in data.get("opers") or []}  # type: ignore[reportUnknownVariableType]
        except FileNotFoundError:
            pass
        except (OSError, yaml.YAMLError) as exc:
            logger.error("Could not read %s: %s", self.config.opers_file, exc)

        try:
            self.motd = self.config.motd_file.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            self.motd = None
        except (OSError, UnicodeDecodeError) as exc:
            logger.error("Could not read %s: %s", self.config.motd_file, exc)
            self.motd = None

    async def rehash(self) -> None:
        self.reload_files()
        for user in self.registered_users:
            await self.refresh_nick_state(user)
        await self.events.emit(Rehashed())

    # -- what the server advertises --------------------------------------------------------------

    @property
    def chanmodes(self) -> tuple[str, str, str, str]:
        """The four CHANMODES groups: list, parameter always, parameter when set, no parameter."""
        return ("b", "k", "l", "".join(sorted(self.channel_flag_modes)))

    def isupport_tokens(self) -> list[str]:
        cfg = self.config
        tokens: dict[str, str | None] = {
            "AWAYLEN": str(cfg.away_length),
            "BOT": "B",
            "CASEMAPPING": "ascii",
            "CHANLIMIT": f"#&:{cfg.max_channels}",
            "CHANMODES": ",".join(self.chanmodes),
            "CHANNELLEN": "50",
            "CHANTYPES": "#&",
            "KICKLEN": str(cfg.kick_length),
            "MAXLIST": f"b:{cfg.max_bans}",
            "MAXTARGETS": str(MAX_TARGETS),
            "MODES": str(MAX_MODES),
            "NETWORK": self.network,
            "NICKLEN": "30",
            "PREFIX": "(ov)@+",
            "STATUSMSG": "@+",
            "TOPICLEN": str(cfg.topic_length),
            "USERLEN": "18",
            "UTF8ONLY": None,
            **self.extra_isupport,
        }
        return [key if value is None else f"{key}={value}" for key, value in tokens.items()]

    def _announce_capability(self, name: str, value: str | None, added: bool) -> None:
        """Tell the clients with cap-notify that a capability appeared or went away."""
        for user in self.connections:
            if "cap-notify" not in user.caps:
                continue
            if added:
                token = f"{name}={value}" if value and user.cap_version >= 302 else name
                user.send(Message("CAP", (user.target, "NEW", token), self.name))
            else:
                user.caps.discard(name)
                user.send(Message("CAP", (user.target, "DEL", name), self.name))

    # -- nicknames -------------------------------------------------------------------------------

    def reserve_nick(self, nick: str) -> None:
        """Keep a nickname for services and bots, nobody else can take it even when it is free."""
        self.reserved_nicks.add(fold(nick))

    def set_nick(self, user: User, nick: str) -> None:
        """Give ``user`` the nick, or raise the error to answer with. No awaiting in here."""
        if not valid_nick(nick):
            raise IRCError(Numeric.ERR_ERRONEUSNICKNAME, nick, text="Erroneous nickname")
        key = fold(nick)
        holder = self.users.get(key)
        if holder is not None and holder is not user:
            raise IRCError(Numeric.ERR_NICKNAMEINUSE, nick, text="Nickname is already in use")
        if key in self.reserved_nicks and not user.is_bot:
            logger.log(ellinetircd.SECURITY, "%s tried to use the reserved nick %s", user, nick)
            raise IRCError(Numeric.ERR_ERRONEUSNICKNAME, nick, text="Erroneous nickname (reserved)")
        if user.nick is not None:
            self.users.pop(fold(user.nick), None)
        user.nick = nick
        self.users[key] = user

    async def change_nick(self, user: User, nick: str) -> None:
        """Change the nick of a registered user and tell whoever shares a channel with them."""
        old_source = user.source
        old_nick = user.nick
        self.set_nick(user, nick)
        message = Message("NICK", (nick,), old_source)
        user.send(message)
        for peer in user.peers():
            peer.send(message)
        if old_nick is not None and old_nick != nick:
            await self.events.emit(NickChanged(user, old_nick))
        await self.refresh_nick_state(user, nick_changed=True)

    # -- accounts --------------------------------------------------------------------------------

    async def refresh_nick_state(self, user: User, *, nick_changed: bool = False) -> None:
        """Work out, for a registered user, whether the nick needs a sign in, and the r and o modes."""
        nick = user.nick
        if nick is None or user.is_bot:
            return
        registered = await self.accounts.exists(nick)
        if user.nick != nick or user.phase is Phase.QUIT:
            return  # changed again or left while we were asking
        self.apply_nick_policy(user, registered, nick_changed=nick_changed)

    def apply_nick_policy(self, user: User, nick_registered: bool, *, nick_changed: bool = False) -> None:
        nick = user.nick
        if nick is None:
            return

        owns = user.identified
        if owns:
            user.modes.add("r")
        else:
            user.modes.discard("r")

        # Operators are named by nick; if the nick has an account they must sign in to it
        should_be_oper = fold(nick) in self.opers
        if nick_changed and user.is_oper and not should_be_oper and user.config_oper:
            user.modes.discard("o")
            user.notice(
                "You have changed to a nickname that is not registered as an operator. You have been removed the o mode."
            )
        if should_be_oper:
            if nick_registered and not owns:
                if user.is_oper and user.config_oper:
                    user.modes.discard("o")
                user.notice(
                    "Your nickname has been registered as an operator. You will be given the o mode once you login with NickServ."
                )
            elif not user.is_oper:
                user.modes.add("o")
                user.config_oper = True
                if nick_registered:
                    user.notice("+o has been granted to you.")
                else:
                    user.notice("Your nickname has been registered as an operator. You have been given the o mode.")
                    user.notice("For security, it is strongly recommended that you create a account with NickServ.")
        elif user.config_oper:
            user.modes.discard("o")
            user.config_oper = False

        needs_sign_in = nick_registered and not owns
        if needs_sign_in and user.phase is Phase.ACTIVE:
            user.phase = Phase.UNIDENTIFIED
            user.notice(
                f"The nickname {nick} is registered. Sign in with {IDENTIFY_HELP} to use it, or pick another nickname with /nick."
            )
        elif not needs_sign_in and user.phase is Phase.UNIDENTIFIED:
            user.phase = Phase.ACTIVE
            if owns:
                user.notice("You are now signed in.")
            else:
                user.notice("You are not using a registered nickname anymore, you can talk again.")

    async def check_credentials(self, user: User, name: str, password: str) -> AuthResult:
        """
        Check a password for NickServ or SASL. Wrong passwords are counted per IP address and
        per account, and once there were too many the passwords are not even looked at until
        the lockout is over.
        """
        ip_key = f"ip:{user.host}"
        account_key = f"account:{fold(name)}"
        wait = self.auth_limiter.retry_after(ip_key, account_key)
        if wait > 0:
            logger.log(ellinetircd.SECURITY, "%s locked out of the accounts, tried account %s", user, name)
            return AuthResult(failure="locked", retry_after=math.ceil(wait))

        account = await self.accounts.verify(name, password)
        if account is not None:
            self.auth_limiter.clear(account_key)
            return AuthResult(account=account)

        logger.log(ellinetircd.SECURITY, "Wrong password from %s for account %s", user, name)
        if await self.accounts.exists(name):
            self.auth_limiter.fail(ip_key, account_key)
            return AuthResult(failure="wrong_password")
        self.auth_limiter.fail(ip_key)  # not the account name, anyone could fill the memory with those
        return AuthResult(failure="no_account")

    async def identify(self, user: User, account: str) -> None:
        """Sign the user in to ``account`` (after NickServ or SASL checked the password)."""
        changed = user.account != account
        user.account = account
        if changed and user.registered:
            message = Message("ACCOUNT", (account,), user.source)
            for peer in user.peers():
                if "account-notify" in peer.caps:
                    peer.send(message)
        if user.registered:
            await self.refresh_nick_state(user)
        await self.events.emit(UserIdentified(user, account))

    async def logout(self, user: User) -> None:
        """Sign the user out of their account. A registered nick then needs a new sign in."""
        if user.account is None:
            return
        user.account = None
        if user.registered:
            message = Message("ACCOUNT", ("*",), user.source)
            for peer in user.peers():
                if "account-notify" in peer.caps:
                    peer.send(message)
            await self.refresh_nick_state(user)

    async def drop_account(self, account: str) -> bool:
        """Delete an account and sign out everybody who was using it. Returns whether it existed."""
        if not await self.accounts.delete(account):
            return False
        for user in list(self.connections):
            if user.account is not None and fold(user.account) == fold(account):
                await self.logout(user)
                user.notice(f"The account {account} has been deleted.")
        return True

    # -- connections -----------------------------------------------------------------------------

    async def handle_connection(self, stream: trio.abc.HalfCloseableStream, secure: bool = False) -> None:
        peer = _peer_address(stream)
        link = StreamLink(stream, peer, secure, self.config.sendq_lines, write_timeout=self.config.timeout)
        user = User(self, link)
        self.connections.add(user)
        bucket = TokenBucket(self.config.flood_burst, self.config.flood_rate)
        logger.info("Connection from %s", user)
        reason = "Connection closed"
        try:
            with trio.CancelScope() as scope:
                link.bind(scope.cancel, lambda: user.disconnect("SendQ exceeded", flush=False))
                async with trio.open_nursery() as nursery:
                    nursery.start_soon(link.run_writer)
                    nursery.start_soon(self._watchdog, user)
                    await self.events.emit(UserConnected(user))
                    async for raw in link.lines():
                        if user.closing:
                            continue
                        user.last_active = time.monotonic()
                        if not user.is_oper and not bucket.take():
                            user.disconnect("Excess Flood")
                            continue
                        await self._handle_line(user, raw)
                    scope.cancel()
        except Exception:
            logger.exception("Error while serving %s", user)
            reason = "Internal server error"
        finally:
            with trio.CancelScope(shield=True):
                await self.remove_user(user, user.quit_reason or reason)
                with trio.move_on_after(2):
                    await stream.aclose()
            logger.info("Connection with %s closed", user)

    async def _handle_line(self, user: User, raw: bytes | TooLong) -> None:
        if isinstance(raw, TooLong):
            user.numeric(Numeric.ERR_INPUTTOOLONG, text="Input line was too long")
            return
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            user.send(
                Message("FAIL", ("*", "INVALID_UTF8", "Message rejected for containing invalid UTF-8"), self.name)
            )
            return
        if not line.strip():
            return

        tags_end = line.find(" ") if line.startswith("@") else -1
        tags_size = tags_end + 1 if tags_end > 0 else 0
        body_size = len(line.encode("utf-8")) - len(line[:tags_size].encode("utf-8"))
        if tags_size > MAX_TAGS_BYTES or body_size > MAX_BODY_BYTES:
            user.numeric(Numeric.ERR_INPUTTOOLONG, text="Input line was too long")
            return

        if not line.startswith(("PING", "PONG")) or logger.isEnabledFor(logging.DEBUG):
            logger.log(ellinetircd.IO, "recv from %s: %s", user, redact_secrets(line))
        try:
            message = parse(line)
        except ParseError as exc:
            logger.debug("Unparsable line from %s: %s", user, exc)
            return
        await self.dispatch(user, message)

    async def _watchdog(self, user: User) -> None:
        """Ping users that went quiet, and drop those that do not answer."""
        quiet_limit = self.config.timeout - self.config.ping_timeout
        pinged_at: float | None = None
        while True:
            now = time.monotonic()
            idle = now - user.last_active
            if pinged_at is not None and user.last_active > pinged_at:
                pinged_at = None
            if idle >= self.config.timeout and not user.is_bot:
                user.disconnect(f"Ping timeout: {int(idle)} seconds", flush=False)
                return
            if idle >= quiet_limit and pinged_at is None:
                pinged_at = now
                user.send(Message("PING", (self.name,)))
            await trio.sleep(min(1.0, max(self.config.ping_timeout / 2, 0.05)))

    async def remove_user(self, user: User, reason: str) -> None:
        """Forget about a user whose connection ended, tell the users who shared a channel with them."""
        if user.phase is Phase.QUIT:
            return
        was_registered = user.registered
        message = Message("QUIT", (reason,), user.source)
        peers = user.peers()
        channels = list(user.channels)
        user.phase = Phase.QUIT
        self.connections.discard(user)
        if user.nick is not None and self.users.get(fold(user.nick)) is user:
            del self.users[fold(user.nick)]
        for channel in channels:
            channel.members.pop(user, None)
            channel.invited.discard(user)
            await self._drop_if_empty(channel)
        user.channels.clear()
        if was_registered:
            for peer in peers:
                peer.send(message)
            await self.events.emit(UserQuit(user, reason))
            self.update_status()

    async def _drop_if_empty(self, channel: Channel) -> None:
        if not channel.members and self.channels.get(fold(channel.name)) is channel:
            del self.channels[fold(channel.name)]
            await self.events.emit(ChannelDestroyed(channel))
            self.update_status()

    async def leave_channel(self, user: User, channel: Channel) -> None:
        """Remove ``user`` from ``channel`` (the caller tells the members), dropping the channel if empty."""
        channel.members.pop(user, None)
        user.channels.discard(channel)
        await self._drop_if_empty(channel)

    async def kill(self, user: User, reason: str) -> None:
        """Disconnect a user and free their nick right now, without waiting for the connection to wind down."""
        user.disconnect(reason)
        await self.remove_user(user, reason)

    # -- dispatching commands --------------------------------------------------------------------

    async def dispatch(self, user: User, message: Message) -> None:
        command = self.commands.get(message.command)
        if command is None:
            user.numeric(Numeric.ERR_UNKNOWNCOMMAND, message.command, text="Unknown command")
            return

        if user.phase not in command.phases:
            if user.registered and command.phases == frozenset({Phase.REGISTERING}):
                user.numeric(Numeric.ERR_ALREADYREGISTERED, text="You may not reregister")
            elif user.phase is Phase.UNIDENTIFIED:
                user.numeric(
                    Numeric.ERR_NOTREGISTERED, text=f"You must sign in to your nickname first: {IDENTIFY_HELP}"
                )
            elif user.phase is Phase.REGISTERING:
                user.numeric(Numeric.ERR_NOTREGISTERED, text="You have not registered")
            return
        if len(message.params) < command.min_params:
            user.numeric(Numeric.ERR_NEEDMOREPARAMS, command.name, text="Not enough parameters")
            return
        if command.oper_only and not user.is_oper:
            user.numeric(Numeric.ERR_NOPRIVILEGES, text="Permission Denied - You're not an IRC operator")
            return

        event = await self.events.emit(CommandReceived(user, message))
        if event.cancelled:
            return

        try:
            result = command.handler(CommandCall(self, user, message))
            if inspect.isawaitable(result):
                await result
        except IRCError as exc:
            user.reply(exc)
        except Disconnect as exc:
            user.disconnect(exc.reason)
        except Exception:
            logger.exception("Command %s of %s failed", command.name, user)
            user.fail(command.name, "INTERNAL_ERROR", "The command failed on the server")

    # -- registration ----------------------------------------------------------------------------

    async def try_register(self, user: User) -> None:
        """Finish registering once the nick, the user, the password and the capabilities are settled."""
        if user.phase is not Phase.REGISTERING or user.nick is None or not user.has_user or user.cap_negotiating:
            return
        if not user.password_ok:
            user.numeric(Numeric.ERR_PASSWDMISMATCH, text="Password incorrect")
            raise Disconnect("Bad password")

        registered = await self.accounts.exists(user.nick)
        if user.phase is not Phase.REGISTERING or user.closing:
            return
        user.phase = Phase.ACTIVE
        self.send_welcome(user)
        self.apply_nick_policy(user, registered)
        self.update_status()
        await self.events.emit(UserRegistered(user))

    async def register_bot(self, bot: Bot, nick: str) -> None:
        self.reserve_nick(nick)
        self.set_nick(bot, nick)
        bot.phase = Phase.ACTIVE
        self.connections.add(bot)
        self.update_status()
        await self.events.emit(UserRegistered(bot))

    def send_welcome(self, user: User) -> None:
        nick = user.target
        user.numeric(Numeric.RPL_WELCOME, text=f"Welcome to the {self.network} Network, {user.source}")
        user.numeric(Numeric.RPL_YOURHOST, text=f"Your host is {self.name}, running version {ellinetircd.__version__}")
        user.numeric(Numeric.RPL_CREATED, text=f"This server was created {self.created_at:%Y-%m-%d %H:%M:%S} UTC")
        letters = "".join(sorted(self.user_modes))
        channel_modes = "".join(sorted(set("bklov") | set(self.channel_flag_modes)))
        user.numeric(Numeric.RPL_MYINFO, self.name, ellinetircd.__version__, letters, channel_modes, "bklov")
        tokens = self.isupport_tokens()
        for start in range(0, len(tokens), 13):
            user.numeric(Numeric.RPL_ISUPPORT, *tokens[start : start + 13], text="are supported by this server")
        self.send_lusers(user)
        self.send_motd(user)
        logger.debug("%s registered", nick)

    def send_lusers(self, user: User) -> None:
        users = self.registered_users
        invisible = sum(1 for u in users if "i" in u.modes)
        opers = sum(1 for u in users if u.is_oper and "i" not in u.modes)
        unknown = len(self.connections) - len(users)
        user.numeric(
            Numeric.RPL_LUSERCLIENT,
            text=f"There are {len(users) - invisible} users and {invisible} invisible on 1 servers",
        )
        if opers:
            user.numeric(Numeric.RPL_LUSEROP, str(opers), text="operator(s) online")
        if unknown > 0:
            user.numeric(Numeric.RPL_LUSERUNKNOWN, str(unknown), text="unknown connection(s)")
        user.numeric(Numeric.RPL_LUSERCHANNELS, str(len(self.channels)), text="channels formed")
        user.numeric(Numeric.RPL_LUSERME, text=f"I have {len(users)} clients and 0 servers")
        user.numeric(
            Numeric.RPL_LOCALUSERS,
            str(len(users)),
            str(len(users)),
            text=f"Current local users {len(users)}, max {len(users)}",
        )
        user.numeric(
            Numeric.RPL_GLOBALUSERS,
            str(len(users)),
            str(len(users)),
            text=f"Current global users {len(users)}, max {len(users)}",
        )

    def send_motd(self, user: User) -> None:
        if self.motd is None:
            user.numeric(Numeric.ERR_NOMOTD, text="MOTD File is missing")
            return
        user.numeric(Numeric.RPL_MOTDSTART, text=f"- {self.name} Message of the day -")
        for line in self.motd:
            for part in chunk_words(line.split(" "), 400) or [""]:
                user.numeric(Numeric.RPL_MOTD, text=f"- {part}")
        user.numeric(Numeric.RPL_ENDOFMOTD, text="End of /MOTD command")

    def update_status(self) -> None:
        self.notifier.status(f"{len(self.registered_users)} users in {len(self.channels)} channels")

    # -- running ---------------------------------------------------------------------------------

    def _tls_context(self) -> ssl.SSLContext:
        assert self.config.tls_cert is not None and self.config.tls_key is not None
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.config.tls_cert, self.config.tls_key)
        return context

    async def serve(
        self,
        *,
        handle_signals: bool = False,
        task_status: trio.TaskStatus[list[int]] = trio.TASK_STATUS_IGNORED,
    ) -> None:
        """
        Listen and serve until :meth:`shutdown`. Started with ``nursery.start()`` it reports the
        ports it listens on (useful when the port is 0).
        """
        cfg = self.config
        async with trio.open_nursery() as nursery:
            self._nursery = nursery
            logger.info(
                "ElliNetIRCd %s starting as %s on network %s (log level %s)",
                ellinetircd.__version__,
                self.name,
                cfg.network,
                cfg.loglevel.upper(),
            )
            plain = await trio.open_tcp_listeners(cfg.port, host=cfg.addr)
            self.ports = [listener.socket.getsockname()[1] for listener in plain]
            nursery.start_soon(functools.partial(trio.serve_listeners, self.handle_connection, plain))
            if cfg.tls_port is not None:
                secure = await trio.open_ssl_over_tcp_listeners(cfg.tls_port, self._tls_context(), host=cfg.addr)
                self.tls_ports = [listener.transport_listener.socket.getsockname()[1] for listener in secure]  # type: ignore[reportAttributeAccessIssue]
                nursery.start_soon(
                    functools.partial(
                        trio.serve_listeners, functools.partial(self.handle_connection, secure=True), secure
                    )
                )
            if handle_signals:
                nursery.start_soon(self._watch_signals)

            await self.plugins.start(nursery)
            await self.events.emit(ServerStarted())
            where = cfg.addr or "all interfaces"
            logger.info("Listening on %s, port(s) %s", where, ", ".join(map(str, self.ports)))
            if self.tls_ports:
                logger.info("Listening for TLS on port(s) %s", ", ".join(map(str, self.tls_ports)))
            self.notifier.ready()
            self.update_status()
            task_status.started(self.ports)

    async def _watch_signals(self) -> None:
        with trio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
            async for _ in signals:
                if self._stopping:
                    raise KeyboardInterrupt
                await self.shutdown("Server shutting down")

    @property
    def stopping(self) -> bool:
        return self._stopping

    def request_shutdown(self, reason: str = "Server shutting down") -> None:
        """Stop the server from a task that the shutdown itself would cancel (a plugin's, for example)."""
        if self._nursery is not None and not self._stopping:
            self._nursery.start_soon(self.shutdown, reason)

    async def shutdown(self, reason: str = "Server shutting down") -> None:
        """Tell everybody, give the connections a moment to flush, and stop."""
        if self._stopping or self._nursery is None:
            return
        self._stopping = True
        self.notifier.stopping()
        self.notifier.status("Terminating connections...")
        await self.events.emit(ServerStopping())
        for user in list(self.connections):
            if not user.is_bot:
                user.disconnect(reason)
        with trio.move_on_after(3):
            while any(not user.is_bot for user in self.connections):  # noqa: ASYNC110 - bounded by the timeout
                await trio.sleep(0.05)
        await self.plugins.stop()
        self._nursery.cancel_scope.cancel()


def _peer_address(stream: Any) -> tuple[str, int]:
    """The IP address and port of the other end, for plain and TLS streams."""
    inner = stream.transport_stream if isinstance(stream, trio.SSLStream) else stream
    try:
        address = inner.socket.getpeername()
    except (OSError, AttributeError):
        return "0.0.0.0", 0
    ip = str(address[0]).split("%", 1)[0]  # fe80::1%eth0
    return ip.removeprefix("::ffff:"), int(address[1])
