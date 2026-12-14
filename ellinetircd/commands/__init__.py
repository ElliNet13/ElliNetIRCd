"""The commands built into the server."""

import importlib

from ellinetircd.commands.registry import CommandRegistry, builtin

_MODULES = ("registration", "messaging", "channels", "modes", "queries")


def builtin_commands() -> CommandRegistry:
    """The registry with every built-in command (importing the modules registers them)."""
    for name in _MODULES:
        importlib.import_module(f"ellinetircd.commands.{name}")
    return builtin


__all__ = ["builtin_commands"]
