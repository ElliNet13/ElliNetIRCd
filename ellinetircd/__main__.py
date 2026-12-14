"""``python -m ellinetircd``"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import trio

import ellinetircd
from ellinetircd.config import DEFAULT_CONFIG_FILE, Config, ConfigError, write_default_config
from ellinetircd.logs import setup_logging
from ellinetircd.server import Server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ellinetircd", description="ElliNetIRCd, an asynchronous IRC server.")
    parser.add_argument(
        "-c", "--config", type=Path, help="TOML configuration file (default: ellinetircd.toml if it exists)"
    )
    parser.add_argument("--version", action="version", version=f"ellinetircd {ellinetircd.__version__}")
    args = parser.parse_args(argv)

    # Nothing was asked for and nothing is there: leave a commented example to edit
    wrote_config = args.config is None and not os.environ.get("CONFIG") and write_default_config()

    try:
        config = Config.load(args.config)
    except ConfigError as exc:
        print(f"ellinetircd: {exc}", file=sys.stderr)
        return 2

    setup_logging(config.loglevel)
    if wrote_config:
        logging.getLogger("ellinetircd").info(
            "No configuration file found, wrote %s with every setting commented out", DEFAULT_CONFIG_FILE
        )
    server = Server(config)
    try:
        trio.run(lambda: server.serve(handle_signals=True))
    except KeyboardInterrupt:
        logging.getLogger(__name__).warning("Interrupted")
    finally:
        server.accounts.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
