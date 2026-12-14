PLUGIN_NAME = "Lua test command"
PLUGIN_ID = "test_lua_command"
PLUGIN_TYPE = Enum.PluginType.COMMAND

function setup(context)
    context:command("LUATEST", function(call)
        call.user:notice("Lua works! You sent " .. call.count .. " parameter(s).")
    end)
end
