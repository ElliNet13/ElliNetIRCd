"""IRC message parsing and serialisation, with IRCv3 message tags."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

# Limits from the IRC and IRCv3 specifications
MAX_BODY_BYTES = 510  # a line without its tags, not counting the trailing CRLF
MAX_TAGS_BYTES = 8191  # '@' + tags + ' '
MAX_LINE_BYTES = MAX_TAGS_BYTES + MAX_BODY_BYTES + 2

type Tags = dict[str, str | None]

_TAG_ESCAPES = {";": "\\:", " ": "\\s", "\\": "\\\\", "\r": "\\r", "\n": "\\n"}
_TAG_UNESCAPES = {":": ";", "s": " ", "\\": "\\", "r": "\r", "n": "\n"}


class ParseError(ValueError):
    """The line is not a valid IRC message."""


def escape_tag_value(value: str) -> str:
    return "".join(_TAG_ESCAPES.get(char, char) for char in value)


def unescape_tag_value(value: str) -> str:
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char != "\\":
            out.append(char)
            continue
        escaped = next(chars, None)
        if escaped is not None:
            out.append(_TAG_UNESCAPES.get(escaped, escaped))
    return "".join(out)


def truncate_utf8(text: str, limit: int) -> str:
    """Cut ``text`` to at most ``limit`` bytes of UTF-8 without splitting a character."""
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")


def _clean(text: str) -> str:
    """Line breaks and NUL would let a parameter smuggle in another message."""
    if "\r" in text or "\n" in text or "\0" in text:
        return text.replace("\r", " ").replace("\n", " ").replace("\0", " ")
    return text


@dataclass(slots=True)
class Message:
    command: str
    params: tuple[str, ...] = ()
    source: str | None = None
    tags: Tags = field(default_factory=dict)

    @classmethod
    def build(
        cls, command: str, *params: str, source: str | None = None, tags: Mapping[str, str | None] | None = None
    ) -> Message:
        return cls(command, params, source, dict(tags) if tags else {})

    def with_tags(self, extra: Mapping[str, str | None]) -> Message:
        return Message(self.command, self.params, self.source, {**self.tags, **extra})

    def param(self, index: int, default: str = "") -> str:
        return self.params[index] if index < len(self.params) else default

    def format_body(self) -> str:
        """The message without tags, the part limited to 512 bytes."""
        parts: list[str] = []
        if self.source:
            parts.append(f":{_clean(self.source)}")
        parts.append(self.command)
        for index, param in enumerate(self.params):
            param = _clean(param)
            last = index == len(self.params) - 1
            if last and (param == "" or " " in param or param.startswith(":")):
                parts.append(f":{param}")
            elif param == "" or " " in param or param.startswith(":"):
                raise ValueError(f"parameter {param!r} of {self.command} must be the last one")
            else:
                parts.append(param)
        return " ".join(parts)

    def format_tags(self) -> str:
        if not self.tags:
            return ""
        rendered = ";".join(
            key if value is None or value == "" else f"{key}={escape_tag_value(value)}"
            for key, value in self.tags.items()
        )
        return f"@{rendered} "

    def serialize(self, with_tags: bool = True) -> str:
        body = truncate_utf8(self.format_body(), MAX_BODY_BYTES)
        return (self.format_tags() if with_tags else "") + body

    def __str__(self) -> str:
        return self.serialize()


def parse_tags(section: str) -> Tags:
    tags: Tags = {}
    for item in section.split(";"):
        if not item:
            continue
        key, separator, value = item.partition("=")
        tags[key] = unescape_tag_value(value) if separator and value else None
    return tags


def parse(line: str) -> Message:
    """Parse one IRC line, without its line ending."""
    if "\0" in line:
        raise ParseError("NUL in message")

    rest = line
    tags: Tags = {}
    if rest.startswith("@"):
        section, _, rest = rest[1:].partition(" ")
        tags = parse_tags(section)
        rest = rest.lstrip(" ")

    source: str | None = None
    if rest.startswith(":"):
        source, _, rest = rest[1:].partition(" ")
        rest = rest.lstrip(" ")
        if not source:
            raise ParseError("empty source")

    rest = rest.lstrip(" ")
    if not rest:
        raise ParseError("no command")

    params: list[str] = []
    command, _, rest = rest.partition(" ")
    while rest:
        rest = rest.lstrip(" ")
        if not rest:
            break
        if rest.startswith(":"):
            params.append(rest[1:])
            break
        param, _, rest = rest.partition(" ")
        params.append(param)

    if not (command.isalpha() or (command.isdigit() and len(command) == 3)) or not command.isascii():
        raise ParseError(f"invalid command {command!r}")

    return Message(command.upper(), tuple(params), source, tags)


def chunk_words(words: Iterable[str], limit: int) -> list[str]:
    """Join ``words`` with spaces into lines of at most ``limit`` bytes each."""
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        if current and len(candidate.encode("utf-8")) > limit:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines
