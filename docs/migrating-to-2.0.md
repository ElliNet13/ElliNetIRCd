# Migrating from 1.x to 2.0

2.0 is a ground-up rewrite on trio, with IRCv3 support. Servers keep working with the same accounts database and
`opers.yaml`, but the plugin API changed.

## Requirements

- Python 3.12 or newer.
- Dependencies were upgraded (`trio`, `argon2-cffi`, `PyYAML`, `lupa`). `cryptography` is no longer needed at runtime.

## Behaviour changes

- The server listens on **all interfaces** by default. Set `addr` (or `ADDR`) to restrict it.
- Configuration can come from a TOML file (`ellinetircd.toml` or `--config`); environment variables still work and
  win over the file. Unknown settings in the file are an error.
- NickServ answers with `NOTICE` instead of `PRIVMSG`.
- Passwords for new accounts must be 8 to 200 characters. Existing accounts keep working.
- NickServ gained `LOGOUT`, `PASSWD`, `SET EMAIL`, `INFO` and `DROP`. OperServ gained `STATS`, `INFO`, `CHANNELS`,
  `KILL`, `GLOBAL`, `DROP`, `RESETPASS` and `UNLOAD`.
- Passwords are checked with per-IP and per-account lockouts (`AUTH_MAX_FAILURES`, `AUTH_LOCKOUT`).
- Clients get flood control and a send queue limit (`FLOOD_BURST`, `FLOOD_RATE`).
- Lines are limited to 512 bytes (8191 more for tags) and must be UTF-8.
- Example plugins only load when `TEST_PLUGINS` is set or the log level is `DEBUG`.
- Plugins are no longer installed from templates; the `templates/` folder and its auto-install are gone.
- The shared bot password (`bot_password.enc`, `DO_NOT_SHARE.key`) is gone. Bot nicknames are reserved by the
  server instead, so there is nothing to protect. Both files can be deleted.

## Plugin API changes

| 1.x | 2.0 |
| --- | --- |
| Several context objects and contextvars | One `PluginContext` passed to `setup(context)` |
| Command handlers got the raw message | Command handlers get a `CommandCall` (`call.user`, `call.param(i)`, `call.reply(text)`) |
| `BotUser` over a socket pair | `context.create_bot(nick)` as an async context manager |
| Hooks by name | Typed events with `context.on(EventType)`, cancellable where it makes sense |
| Unregistering by hand | Everything registered is undone when the plugin unloads |

New: capabilities, `ISUPPORT` tokens, channel and user modes, timers, shared services, plugin dependencies,
per-plugin `[plugins.<id>]` configuration and a private data directory. See [plugins.md](plugins.md).

Python plugins that import from `ellinetircd.PluginAPI` keep that entry point, but the names it exports are new,
so expect to port them. Lua plugins use `context:command(name, function(call) ... end)`.
