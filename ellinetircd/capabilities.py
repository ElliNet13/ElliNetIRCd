"""IRCv3 capabilities the server offers."""

from __future__ import annotations

from collections.abc import Callable

BUILTIN: dict[str, str | None] = {
    "account-notify": None,
    "account-tag": None,
    "away-notify": None,
    "cap-notify": None,
    "echo-message": None,
    "extended-join": None,
    "invite-notify": None,
    "message-tags": None,
    "multi-prefix": None,
    "sasl": "PLAIN",
    "server-time": None,
    "setname": None,
    "userhost-in-names": None,
}


class Capabilities:
    def __init__(self, on_change: Callable[[str, str | None, bool], None] | None = None) -> None:
        self._values: dict[str, str | None] = dict(BUILTIN)
        self._on_change = on_change

    def __contains__(self, name: str) -> bool:
        return name in self._values

    def names(self) -> list[str]:
        return sorted(self._values)

    def value(self, name: str) -> str | None:
        return self._values.get(name)

    def tokens(self, with_values: bool) -> list[str]:
        """``name`` or ``name=value`` for each capability, as CAP LS lists them."""
        return [f"{name}={value}" if with_values and value else name for name, value in sorted(self._values.items())]

    def add(self, name: str, value: str | None = None) -> None:
        """Offer a capability. Clients with ``cap-notify`` are told."""
        self._values[name] = value
        if self._on_change:
            self._on_change(name, value, True)

    def remove(self, name: str) -> None:
        removed = self._values.pop(name, None) is not None or name in BUILTIN
        if removed and self._on_change:
            self._on_change(name, None, False)
