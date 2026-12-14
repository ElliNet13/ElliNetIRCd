"""Example: a language plugin. It teaches the server that ``.test`` files are plugins."""

from types import SimpleNamespace

from ellinetircd.PluginAPI import CommandCall, Language, Plugin, PluginContext, PluginType

PLUGIN_TYPE = PluginType.LANGUAGE
PLUGIN_NAME = "Test language"
PLUGIN_ID = "test_language"


class TestLanguage(Language):
    __test__ = False

    def check(self, file_extension: str) -> bool:
        return file_extension == ".test"

    def create_plugin(self, code: str, filename: str = "No name") -> Plugin:
        """The file's first line is the name of a command, its second the reply to give."""
        command, reply = code.splitlines()[:2]

        def setup(context: PluginContext) -> None:
            def handler(call: CommandCall) -> None:
                call.user.notice(reply)

            context.command(command, handler)

        module = SimpleNamespace(
            __name__=filename,
            PLUGIN_NAME=f"Test language: {command}",
            PLUGIN_ID=f"test_language_{command}",
            PLUGIN_TYPE=PluginType.COMMAND,
            setup=setup,
        )
        return Plugin.from_module(module, source=filename)


def setup(context: PluginContext) -> None:
    context.add_language(TestLanguage(context))
