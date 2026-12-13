# Copyright (c) 2026 ElliNet13
# Licensed under the GNU General Public License v3.0 or later.

from importlib.resources import files
from pathlib import Path
import shutil
import os
import re
import signal

from typing import TYPE_CHECKING, Optional

import ellinetircd

if TYPE_CHECKING:
    from ellinetircd.user import User
    from ellinetircd.server import ServLocal

async def send_system_message(user: "User", messages: str|list[str], error: bool = False, custom_numeric: Optional[int] = None) -> None:
    servlocal: "ServLocal" = ellinetircd.servlocal.get()

    message_type = (
        custom_numeric if custom_numeric is not None else "400"
    ) if error else "NOTICE"

    messages_new = [messages] if isinstance(messages, str) else list(messages)

    for i, message in enumerate(messages_new):
        messages_new[i] = f":{servlocal.host} {message_type} {user.nick} :{message}"

    await user.send(messages_new)

def install_template(name: str, destination: Path) -> None:
    template = files("ellinetircd").joinpath("templates", name)

    destination.parent.mkdir(parents=True, exist_ok=True)

    if not destination.exists():
        with template.open("rb") as source:
            with destination.open("wb") as target:
                shutil.copyfileobj(source, target)

def install_templates(destination: Path = Path(".").resolve()) -> None:
    """Install all bundled YAML templates into the destination directory."""
    templates = files("ellinetircd").joinpath("templates")

    destination.mkdir(parents=True, exist_ok=True)

    for template in templates.iterdir():
        if not template.is_file() or template.name.endswith((".yaml", ".yml")) is False:
            continue

        target = destination / template.name

        if target.exists():
            continue

        with template.open("rb") as source, target.open("wb") as output:
            shutil.copyfileobj(source, output)

def find_user_from_nick(nick: str, ignore_case: bool = False) -> Optional["User"]:
    servlocal: "ServLocal" = ellinetircd.servlocal.get()

    for user in servlocal.users.values():
        if user.nick is None:
            continue
        if user.nick == nick or (ignore_case and user.nick.lower() == nick.lower()):
            return user
    return None

def normalize_mask(mask: str) -> str:
    """
    Turn whatever a user typed into a full ``nick!user@host`` mask:
    ``bob`` -> ``bob!*@*``, ``bob!~bob`` -> ``bob!~bob@*``, ``*@1.2.3.4`` -> ``*!*@1.2.3.4``.
    """
    if "!" not in mask and "@" not in mask:
        return f"{mask}!*@*"
    if "!" not in mask:
        return f"*!{mask}"
    if "@" not in mask:
        return f"{mask}@*"
    return mask

def mask_matches(mask: str, hostmask: str) -> bool:
    """
    Case-insensitive match of an IRC mask (``*`` and ``?`` wildcards) against a hostmask.

    Done by hand and not with a regex: masks are typed by users, and ``*a*a*a*a*b``
    would make a regex backtrack for ages while it blocks the whole server.
    Runs in O(len(mask) * len(hostmask)) at worst.
    """
    mask = mask.lower()
    text = hostmask.lower()
    m = t = 0
    star = -1  # position of the last * of the mask
    mark = 0   # where in the text that * is currently believed to end
    while t < len(text):
        if m < len(mask) and mask[m] == "*":
            star, mark = m, t
            m += 1
        elif m < len(mask) and (mask[m] == "?" or mask[m] == text[t]):
            m += 1
            t += 1
        elif star != -1:
            m = star + 1
            mark += 1
            t = mark
        else:
            return False
    while m < len(mask) and mask[m] == "*":
        m += 1
    return m == len(mask)

_SECRET_RE = re.compile(
    r"^(?P<source>:\S+ )?(?P<command>PASS|(?:PRIVMSG|NOTICE) NickServ :(?:IDENTIFY|LOGIN|REGISTER|GHOST))\b.*$",
    re.IGNORECASE,
)

def redact_secrets(line: str | bytes) -> str:
    """ Hide passwords of a raw IRC line (PASS, and what is sent to NickServ) so it can be logged. """
    if isinstance(line, bytes):
        line = line.decode(errors="replace")
    return _SECRET_RE.sub(lambda m: f"{m.group('source') or ''}{m.group('command')} ***", line)

async def shutdown() -> None:
    """Shut down the server."""
    servlocal: "ServLocal" = ellinetircd.servlocal.get()
    for user in list(servlocal.users.values()):
        await send_system_message(user, "Server is shutting down", error=True)
    os.kill(os.getpid(), signal.SIGINT)
    return

class Fuse:
    def __init__(self) -> None:
        self.__blown = False

    def __bool__(self) -> bool:
        return not self.__blown

    def __call__(self) -> bool:
        is_blown = self.__blown
        self.blow()
        return is_blown

    @property
    def blown(self) -> bool:
        return self.__blown

    def blow(self) -> None:
        self.__blown = True