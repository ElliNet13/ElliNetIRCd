"""Server configuration: defaults, then a TOML file, then environment variables."""

from __future__ import annotations

import dataclasses
import logging
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from socket import gethostname
from typing import Any, get_type_hints

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_FILE = Path("ellinetircd.toml")


def server_name(host: str) -> str:
    """
    The name the server uses for itself. IRC clients tell a server from a person by the dot in the name, so a
    plain hostname such as ``my-pc`` would make the server's notices look like messages from a user called
    ``my-pc`` and open a private window for them.
    """
    return host if "." in host else f"{host}.local"


class ConfigError(Exception):
    """The configuration is invalid."""


def write_default_config(path: Path = DEFAULT_CONFIG_FILE) -> bool:
    """
    Write the commented example configuration to ``path`` unless something is already there.
    Returns whether it was written. A folder that cannot be written to is not an error.
    """
    template = files("ellinetircd").joinpath("example_config.toml").read_text(encoding="utf-8")
    try:
        with path.open("x", encoding="utf-8") as handle:  # "x": never overwrite, even if it appears meanwhile
            handle.write(template)
    except FileExistsError:
        return False
    except OSError as exc:
        logger.warning("Could not write %s: %s", path, exc)
        return False
    return True


@dataclass(slots=True)
class Config:
    # Identity
    host: str = field(default_factory=gethostname)
    network: str = "ElliNetIRCd"

    # Listening
    addr: str | None = None  # None: every interface
    port: int = 6667
    tls_port: int | None = None
    tls_cert: Path | None = None
    tls_key: Path | None = None
    password: str | None = None

    # Connections
    timeout: int = 60
    ping_timeout: int = 5
    flood_burst: int = 20
    flood_rate: float = 2.0  # lines per second a connection earns back
    sendq_lines: int = 4096

    # Limits
    max_channels: int = 50
    max_bans: int = 50
    topic_length: int = 390
    kick_length: int = 255
    away_length: int = 200

    # Accounts and brute force protection
    auth_max_failures: int = 5
    auth_lockout: int = 300
    accounts_db: Path = Path("accounts.db")

    # Files
    data_dir: Path = Path(".")
    motd_file: Path = Path("motd.txt")
    opers_file: Path = Path("opers.yaml")

    # Plugins
    plugin_dirs: list[Path] = field(default_factory=lambda: [Path("plugins")])
    load_test_plugins: bool = False
    plugins: dict[str, dict[str, Any]] = field(default_factory=dict)  # [plugins.<id>] tables

    loglevel: str = "INFO"

    def validate(self) -> None:
        if (self.tls_port is not None) != (self.tls_cert is not None and self.tls_key is not None):
            raise ConfigError("tls_port, tls_cert and tls_key must be set together")
        if self.timeout <= self.ping_timeout:
            raise ConfigError("timeout must be longer than ping_timeout")
        if self.flood_burst < 1 or self.flood_rate <= 0:
            raise ConfigError("flood_burst must be at least 1 and flood_rate above 0")
        if self.loglevel.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError(f"unknown loglevel {self.loglevel!r}")

    @classmethod
    def load(cls, path: Path | None = None, env: Mapping[str, str] | None = None) -> Config:
        """
        Build the configuration. ``path`` is a TOML file (``ellinetircd.toml`` is used
        if it exists and no path is given); environment variables override it.
        """
        env = os.environ if env is None else env
        if path is None and env.get("CONFIG"):
            path = Path(env["CONFIG"])
        explicit = path is not None
        path = path or DEFAULT_CONFIG_FILE

        values: dict[str, Any] = {}
        if path.is_file():
            try:
                with path.open("rb") as handle:
                    values = tomllib.load(handle)
            except tomllib.TOMLDecodeError as exc:
                raise ConfigError(f"{path}: {exc}") from exc
        elif explicit:
            raise ConfigError(f"{path}: no such file")

        values = _coerce_all(values, source=str(path))
        values.update(_coerce_all(_from_environment(env), source="environment"))

        config = cls(**values)
        config.validate()
        return config


_ENV_NAMES = {
    "host": "HOST",
    "network": "NETWORK",
    "addr": "ADDR",
    "port": "PORT",
    "tls_port": "TLS_PORT",
    "tls_cert": "TLS_CERT",
    "tls_key": "TLS_KEY",
    "password": "PASS",
    "timeout": "TIMEOUT",
    "ping_timeout": "PING_TIMEOUT",
    "flood_burst": "FLOOD_BURST",
    "flood_rate": "FLOOD_RATE",
    "auth_max_failures": "AUTH_MAX_FAILURES",
    "auth_lockout": "AUTH_LOCKOUT",
    "accounts_db": "ACCOUNTS_DB",
    "data_dir": "DATA_DIR",
    "motd_file": "MOTD_FILE",
    "opers_file": "OPERS_FILE",
    "load_test_plugins": "TEST_PLUGINS",
    "loglevel": "LOGLEVEL",
}


def _from_environment(env: Mapping[str, str]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, name in _ENV_NAMES.items():
        if env.get(name):
            found[key] = env[name]
    if env.get("PLUGIN_DIRS"):
        found["plugin_dirs"] = env["PLUGIN_DIRS"].split(os.pathsep)
    return found


def _coerce_all(values: Mapping[str, Any], source: str) -> dict[str, Any]:
    hints = get_type_hints(Config)
    known = {f.name for f in dataclasses.fields(Config)}
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in known:
            raise ConfigError(f"{source}: unknown setting {key!r}")
        try:
            out[key] = _coerce(value, hints[key])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{source}: bad value for {key!r}: {exc}") from exc
    return out


def _coerce(value: Any, hint: Any) -> Any:
    """Turn a TOML value or an environment string into the type of the setting."""
    args = [a for a in getattr(hint, "__args__", ()) if a is not type(None)]
    if args and len(args) == 1 and getattr(hint, "__origin__", None) is not list and hint not in (dict,):
        hint = args[0]
    origin = getattr(hint, "__origin__", None)

    if origin is list:
        items = value if isinstance(value, list) else [value]
        return [Path(str(item)) for item in items]  # type: ignore[reportUnknownVariableType]
    if origin is dict:
        if not isinstance(value, dict):
            raise TypeError("expected a table")
        return value
    if hint is bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{value!r} is not a boolean")
    if hint is int:
        if isinstance(value, bool):
            raise TypeError("expected a number")
        return int(value)
    if hint is float:
        return float(value)
    if hint is Path:
        return Path(str(value))
    if hint is str:
        return str(value)
    return value
