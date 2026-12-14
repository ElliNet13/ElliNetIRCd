"""Example: plugins can live in subfolders."""

from ellinetircd.PluginAPI import CommandCall, PluginContext, PluginType

PLUGIN_TYPE = PluginType.COMMAND
PLUGIN_NAME = "Folder test command"
PLUGIN_ID = "test_folder_command"


def setup(context: PluginContext) -> None:
    @context.command("TESTFOLDER")
    def test_folder(call: CommandCall) -> None:
        call.user.notice("Test folder command works!")
