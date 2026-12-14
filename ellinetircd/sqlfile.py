"""Keep SQL in ``.sql`` files: queries are separated by ``-- name: <query_name>`` lines."""

from __future__ import annotations

from importlib.resources import files


def load_queries(*resource: str) -> dict[str, str]:
    """Read a packaged SQL file (e.g. ``load_queries("sql", "accounts.sql")``) into ``{name: sql}``."""
    text = files("ellinetircd").joinpath(*resource).read_text(encoding="utf-8")
    queries: dict[str, str] = {}
    name: str | None = None
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("-- name:"):
            if name is not None:
                queries[name] = "\n".join(lines).strip()
            name = line.removeprefix("-- name:").strip()
            lines = []
        elif name is not None:
            lines.append(line)
    if name is not None:
        queries[name] = "\n".join(lines).strip()
    return queries
