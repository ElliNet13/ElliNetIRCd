"""
Everything a plugin author needs, in one import::

    from ellinetircd.PluginAPI import PluginContext, PluginType, UserJoined

A plugin is a Python module (or a script in a language a LANGUAGE plugin added) that defines
``PLUGIN_NAME``, ``PLUGIN_ID`` and ``setup(context)``. See docs/plugins.md.
"""

from ellinetircd.commands.registry import ACTIVE, ANYTIME, REGISTERED, REGISTERING, CommandCall
from ellinetircd.errors import Disconnect, IRCError
from ellinetircd.events import (
    CancellableEvent,
    ChannelCreated,
    ChannelDestroyed,
    ChannelModeChanged,
    CommandReceived,
    Event,
    MessageSending,
    NickChanged,
    Rehashed,
    ServerStarted,
    ServerStopping,
    TopicChanged,
    UserConnected,
    UserIdentified,
    UserJoined,
    UserJoining,
    UserKicked,
    UserModeChanged,
    UserParted,
    UserQuit,
    UserRegistered,
)
from ellinetircd.plugins import Language, Plugin, PluginBase, PluginContext, PluginType
from ellinetircd.plugins.context import CommandContext, GenericContext, LanguageContext
from ellinetircd.protocol.message import Message
from ellinetircd.protocol.numerics import Numeric
from ellinetircd.user import Bot, BotMessage, Phase, User

__all__ = [
    "ACTIVE",
    "ANYTIME",
    "REGISTERED",
    "REGISTERING",
    "Bot",
    "BotMessage",
    "CancellableEvent",
    "ChannelCreated",
    "ChannelDestroyed",
    "ChannelModeChanged",
    "CommandCall",
    "CommandContext",
    "CommandReceived",
    "Disconnect",
    "Event",
    "GenericContext",
    "IRCError",
    "Language",
    "LanguageContext",
    "Message",
    "MessageSending",
    "NickChanged",
    "Numeric",
    "Phase",
    "Plugin",
    "PluginBase",
    "PluginContext",
    "PluginType",
    "Rehashed",
    "ServerStarted",
    "ServerStopping",
    "TopicChanged",
    "User",
    "UserConnected",
    "UserIdentified",
    "UserJoined",
    "UserJoining",
    "UserKicked",
    "UserModeChanged",
    "UserParted",
    "UserQuit",
    "UserRegistered",
]
