"""What a plugin is, and the language handlers that turn other file types into plugins."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ellinetircd.plugins.context import PluginContext

logger = logging.getLogger(__name__)


class PluginRequirementError(Exception):
    """A plugin is missing something it must define, or defines it wrongly."""


class PluginType(Enum):
    """
    The kind decides when a plugin starts. Every kind gets the same :class:`PluginContext`
    and can do everything, the names say what the plugin is mostly for.
    """

    LANGUAGE = "language"  # teaches the server a file type; started first, before other languages are needed
    COMMAND = "command"  # adds commands
    GENERIC = "generic"  # anything else: bots, services, timers, event handlers


def _get(module: Any, name: str, default: Any = None) -> Any:
    try:
        value = getattr(module, name)
    except (AttributeError, KeyError):
        return default
    return default if value is None else value


class Plugin:
    """A plugin module (a Python module, or the globals of a script in another language)."""

    def __init__(
        self,
        name: str,
        module: Any,
        *,
        id: str | None = None,  # noqa: A002
        type: PluginType | None = None,  # noqa: A002
        version: str = "0",
        depends: tuple[str, ...] = (),
        source: str = "",
    ) -> None:
        self.name = name
        self.module = module
        self.id = id or _get(module, "PLUGIN_ID") or name
        if not id and _get(module, "PLUGIN_ID") is None:
            logger.warning("Plugin %s has no PLUGIN_ID attribute. Name will be used instead.", name)
        self.type = type or _get(module, "PLUGIN_TYPE", PluginType.GENERIC)
        self.version = str(_get(module, "PLUGIN_VERSION", version))
        self.depends = tuple(str(d) for d in (_get(module, "PLUGIN_DEPENDS", depends) or ()))
        self.source = source

    def __str__(self) -> str:
        return f"{self.name} (ID: {self.id})"

    def __repr__(self) -> str:
        return f"<Plugin {self.id} {self.type.name}>"

    @classmethod
    def from_module(cls, module: Any, *, source: str = "") -> Plugin:
        """Check a module defines ``PLUGIN_NAME`` and ``setup`` and build the plugin from it."""
        label = _get(module, "__name__", source or "plugin")
        name = _get(module, "PLUGIN_NAME")
        if not isinstance(name, str):
            raise PluginRequirementError(f"Plugin {label!r} must define PLUGIN_NAME as a string.")
        if not callable(_get(module, "setup")):
            raise PluginRequirementError(f"Plugin {label!r} must define a setup(context) function.")
        plugin_type = _get(module, "PLUGIN_TYPE", PluginType.GENERIC)
        if not isinstance(plugin_type, PluginType):
            raise PluginRequirementError(f"Plugin {label!r} has an unknown PLUGIN_TYPE {plugin_type!r}.")
        return cls(name, module, source=source or str(label))

    @property
    def setup(self) -> Callable[[PluginContext], Awaitable[None] | None]:
        return self.module.setup

    @property
    def teardown(self) -> Callable[[PluginContext], Awaitable[None] | None] | None:
        return _get(self.module, "teardown")


PluginBase = Plugin  # the name plugins of 1.x used


class Language:
    """
    Teaches the server to load plugins written in another language. Register an instance
    from a LANGUAGE plugin with ``context.add_language(...)``.
    """

    def __init__(self, context: PluginContext | None = None) -> None:
        self._context = context

    def check(self, file_extension: str) -> bool:
        """Whether files with this extension (``".lua"``) are handled by this language."""
        raise NotImplementedError("A language must implement the check method!")

    def create_plugin(self, code: str, filename: str = "No name") -> Plugin:
        """Build a plugin from the contents of a file."""
        raise NotImplementedError("A language must implement the create_plugin method!")
