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
directory, or `--config`), and the defaults. See [`ellinetircd.example.toml`](ellinetircd.example.toml) for every
option. The server listens on all interfaces unless you set `addr`.

| Environment variable | Setting | Default |
| --- | --- | --- |
| `HOST` | `host`, the server name | the machine's hostname |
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
| `LOGLEVEL` | `DEBUG`, `INFO`, `WARNING`, ... | `WARNING` |
| `CONFIG` | path of the TOML file | `ellinetircd.toml` |

### Operators

`opers.yaml` lists the nicknames that become operators. If such a nickname has an account, the user must sign in to
it first.

```yaml
- YourNick
```

## Plugins

Drop `.py` or `.lua` files (or packages) in the `plugins` folder. See [docs/plugins.md](docs/plugins.md) for the
plugin API, and `ellinetircd/test_plugins` for small examples (start with `TEST_PLUGINS=1`).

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
