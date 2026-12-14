"""Logging setup for the command line."""

from __future__ import annotations

import logging
import sys

import ellinetircd

_COLORS = {
    logging.DEBUG: "34",
    ellinetircd.IO: "37",
    logging.INFO: "32",
    logging.WARNING: "33",
    logging.ERROR: "31",
    ellinetircd.SECURITY: "35",
    logging.CRITICAL: "97;41",
}


class ColorFormatter(logging.Formatter):
    """Colours the level name with ANSI escapes, for terminals."""

    def format(self, record: logging.LogRecord) -> str:
        color = _COLORS.get(record.levelno, "0")
        original = record.levelname
        record.levelname = f"\033[1;{color}m{original}\033[0m"
        try:
            return super().format(record)
        finally:
            record.levelname = original


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stderr)
    fmt = "%(asctime)s [%(levelname)s] %(message)s"
    formatter_class = ColorFormatter if sys.stderr.isatty() else logging.Formatter
    handler.setFormatter(formatter_class(fmt, datefmt="%H:%M:%S"))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    logging.getLogger("ellinetircd").setLevel(level.upper())
