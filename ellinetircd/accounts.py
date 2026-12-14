"""NickServ accounts, stored in SQLite with Argon2 password hashes."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

import trio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from ellinetircd.sqlfile import load_queries

logger = logging.getLogger(__name__)


class AccountExistsError(Exception):
    """An account with that name already exists."""


class AccountStore:
    """
    All the database work happens in worker threads (hashing is slow on purpose and
    SQLite blocks), so the server keeps serving the other connections meanwhile.
    """

    def __init__(self, path: Path) -> None:
        self._queries = load_queries("sql", "accounts.sql")
        self._hasher = PasswordHasher()
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, autocommit=True)
        self._db.execute(self._queries["schema"])

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- synchronous parts, run in threads ---------------------------------------------------

    def _exists(self, name: str) -> bool:
        with self._lock:
            return self._db.execute(self._queries["exists"], (name,)).fetchone() is not None

    def _add(self, name: str, password: str, email: str | None) -> str:
        password_hash = self._hasher.hash(password)
        with self._lock:
            try:
                self._db.execute(self._queries["add"], (name, password_hash, email, int(time.time())))
            except sqlite3.IntegrityError as exc:
                raise AccountExistsError(name) from exc
        return name

    def _verify(self, name: str, password: str) -> str | None:
        with self._lock:
            row = self._db.execute(self._queries["get"], (name,)).fetchone()
        if row is None:
            return None
        canonical, password_hash = row
        try:
            self._hasher.verify(password_hash, password)
        except (VerificationError, InvalidHashError):
            return None
        if self._hasher.check_needs_rehash(password_hash):
            with self._lock:
                self._db.execute(self._queries["set_hash"], (self._hasher.hash(password), canonical))
        return canonical

    # -- asynchronous API ----------------------------------------------------------------------

    async def exists(self, name: str) -> bool:
        return await trio.to_thread.run_sync(self._exists, name)

    async def register(self, name: str, password: str, email: str | None = None) -> str:
        """Create an account, raises :class:`AccountExistsError` if the name is taken."""
        return await trio.to_thread.run_sync(self._add, name, password, email)

    async def verify(self, name: str, password: str) -> str | None:
        """The canonical name of the account if ``password`` is its password, else ``None``."""
        return await trio.to_thread.run_sync(self._verify, name, password)
