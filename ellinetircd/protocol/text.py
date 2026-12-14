"""Names, case mapping and masks."""

from __future__ import annotations

import re

CHANNEL_PREFIXES = "#&"
NICK_LENGTH = 30
CHANNEL_LENGTH = 50
USER_LENGTH = 18

_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

# Letters and the characters of RFC 2812 first, then digits and "-" too
_NICK_RE = re.compile(r"[A-Za-z_\[\]\\`^{|}][A-Za-z0-9_\-\[\]\\`^{|}]*")
_USERNAME_JUNK_RE = re.compile(r"[^A-Za-z0-9_.\-]")


def fold(name: str) -> str:
    """Case-insensitive key of a nickname or channel name (the ``ascii`` CASEMAPPING)."""
    return name.translate(_ASCII_LOWER)


def is_channel(target: str) -> bool:
    return target.startswith(tuple(CHANNEL_PREFIXES))


def valid_nick(nick: str) -> bool:
    return len(nick) <= NICK_LENGTH and _NICK_RE.fullmatch(nick) is not None


def valid_channel(name: str) -> bool:
    if not 2 <= len(name) <= CHANNEL_LENGTH or not is_channel(name):
        return False
    return not any(char in name for char in " ,\a\0\r\n")


def clean_username(username: str) -> str:
    """The ``user`` part of a hostmask, there is no ident lookup so it is only decoration."""
    cleaned = _USERNAME_JUNK_RE.sub("", username)[:USER_LENGTH]
    return cleaned or "user"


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


def mask_matches(mask: str, text: str) -> bool:
    """
    Case-insensitive match of a mask (``*`` and ``?`` wildcards) against ``text``.

    Done by hand and not with a regex: masks are typed by users, and ``*a*a*a*a*b``
    would make a regex backtrack for ages while it blocks the whole server. Runs in
    O(len(mask) * len(text)) at worst.
    """
    mask = fold(mask)
    text = fold(text)
    m = t = 0
    star = -1  # position of the last * of the mask
    mark = 0  # where in the text that * is currently believed to end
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
    r"^(?P<tags>@\S+ )?(?P<source>:\S+ )?"
    r"(?P<command>PASS|AUTHENTICATE|(?:PRIVMSG|NOTICE) (?:NickServ :(?:IDENTIFY|LOGIN|REGISTER|GHOST|PASSWD|CHANGEPASS|DROP)|OperServ :RESETPASS))\b.*$",
    re.IGNORECASE,
)


def redact_secrets(line: str | bytes) -> str:
    """Hide the passwords of a raw line (PASS, SASL, what is sent to NickServ) so it can be logged."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    return _SECRET_RE.sub(lambda m: f"{m.group('tags') or ''}{m.group('source') or ''}{m.group('command')} ***", line)
