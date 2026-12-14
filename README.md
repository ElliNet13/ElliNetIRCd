# ElliNetIRCd

An asynchronous IRC server written in Python, built on [trio](https://trio.readthedocs.io/), with a plugin system
that lets you add commands, bots, capabilities and modes without touching the server.

## Features

- Modern IRC: [IRCv3](https://ircv3.net/) message tags, `CAP LS 302`, SASL PLAIN, `server-time`, `echo-message`,
  `account-tag`, `account-notify`, `away-notify`, `extended-join`, `multi-prefix`, `userhost-in-names`,
  `invite-notify`, `setname`, `message-tags` with `TAGMSG`, standard replies, `UTF8ONLY`, the `B` bot mode and `STATUSMSG`
- Channels with bans, keys, limits, invite-only, moderated, topic lock and the usual `o`/`v` prefixes
- Accounts: NickServ (`REGISTER`, `IDENTIFY`, `GHOST`) with Argon2 password hashing, and brute force lockouts
- Operators from `opers.yaml`, OperServ for administration
- TLS, flood control, send queue limits, ping watchdog, graceful shutdown, systemd notifications
- Plugins in Python and Lua, with events, dependencies, bots, services and per-plugin configuration

## Install

ElliNetIRCd needs Python 3.12 or newer.

```bash
python -m pip install ellinetircd
```

## Run

```bash
ellinetircd                       # or: python -m ellinetircd
ellinetircd --config my.toml
```

Settings come from, in order of priority: environment variables, a TOML file (`ellinetircd.toml` in the working
directory, or `--config`), and the defaults. If there is no
config file the first start writes `ellinetircd.toml` with every option commented out (it is
[`example_config.toml`](ellinetircd/example_config.toml)). The server listens on all interfaces unless you set `addr`.

| Environment variable | Setting | Default |
| --- | --- | --- |
| `HOST` | `host`, the server name. A name without a dot gets `.local` added: clients use the dot to tell a server from a person | the machine's hostname |
| `NETWORK` | `network` | `ElliNetIRCd` |
| `ADDR`, `PORT` | `addr`, `port` | every interface, `6667` |
| `PASS` | `password`, server password | none |
| `TLS_PORT`, `TLS_CERT`, `TLS_KEY` | TLS listener | off |
| `TIMEOUT`, `PING_TIMEOUT` | idle time before a ping, time to answer | `60`, `5` |
| `FLOOD_BURST`, `FLOOD_RATE` | flood control | `20`, `2.0` |
| `AUTH_MAX_FAILURES`, `AUTH_LOCKOUT` | wrong passwords before a lockout, and its length in seconds | `5`, `300` |
| `ACCOUNTS_DB`, `DATA_DIR` | where accounts and plugin data live | `accounts.db`, `.` |
| `MOTD_FILE`, `OPERS_FILE` | message of the day, operators | `motd.txt`, `opers.yaml` |
| `PLUGIN_DIRS` | plugin folders, separated like `PATH` | `plugins` |
| `TEST_PLUGINS` | load the example plugins | off |
| `LOGLEVEL` | `DEBUG`, `INFO`, `WARNING`, ... | `INFO` |
| `CONFIG` | path of the TOML file | `ellinetircd.toml` |

### Operators

`opers.yaml` lists the nicknames that become operators. If such a nickname has an account, the user must sign in to
it first. `/msg OperServ REHASH` reads the file again.

```yaml
opers:
  - YourNick
```

### Services

Talk to them with `/msg NickServ HELP` and `/msg OperServ HELP`.

| NickServ | |
| --- | --- |
| `REGISTER <password> [email]` | Create an account for your nickname (passwords are 8 to 200 characters) |
| `IDENTIFY <password>` / `LOGOUT` | Sign in and out |
| `PASSWD <old> <new>` | Change your password |
| `SET EMAIL <address\|NONE>` | Change or remove the stored email |
| `INFO [nickname]` | When it was registered; the email is shown to the owner and to operators only |
| `GHOST <nickname> <password>` | Disconnect someone using your nickname |
| `DROP <password>` | Delete your account for good |

| OperServ (operators only) | |
| --- | --- |
| `STATS`, `INFO <nick>`, `CHANNELS` | Server load, who someone is, every channel (secret ones too) |
| `KILL <nick> [reason]`, `GLOBAL <message>` | Disconnect a user, notice everybody |
| `DROP <account>`, `RESETPASS <account> <password>` | Delete an account, set a new password |
| `PLUGINS`, `UNLOAD <id>` | List plugins, stop one |
| `REHASH`, `SHUTDOWN [reason]` | Reload the opers and MOTD files, stop the server |

Everything an operator changes is written to the log at `SECURITY` level.

## Plugins

Drop `.py` or `.lua` files (or packages) in the `plugins` folder. See [docs/plugins.md](docs/plugins.md) for the
plugin API, and `ellinetircd/test_plugins` for small examples (start with `TEST_PLUGINS=1`).

## Executables

Releases include single-file executables for Linux and Windows, see [docs/building-executables.md](docs/building-executables.md).

## Upgrading from 1.x

2.0 is a rewrite and breaks plugins, see [docs/migrating-to-2.0.md](docs/migrating-to-2.0.md).

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
pyright
pytest
```

More guides are on the [wiki](https://github.com/ElliNet13/ellinetircd/wiki).

## License

GPL-3.0, see [LICENSE](LICENSE).
