"""Example: a command plugin. Loaded when the log level is DEBUG or test_plugins is on."""

from ellinetircd.PluginAPI import CommandCall, PluginContext, PluginType

PLUGIN_TYPE = PluginType.COMMAND
PLUGIN_NAME = "Test command"
PLUGIN_ID = "test_command"


def setup(context: PluginContext) -> None:
    @context.command("TEST", help="TEST [text]")
    def test(call: CommandCall) -> None:
        call.user.notice(f"Test command works! {' '.join(call.params)}".strip())
