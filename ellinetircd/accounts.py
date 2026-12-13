from ellinetircd.encryption import open_encrypted, generate_password
from importlib.resources import files
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from typing import Optional
from pathlib import Path
import logging
import sqlite3
import time

logger = logging.getLogger("ellinetircd.encryption")

DATABASE_PATH = Path("accounts.db")
password_hasher = PasswordHasher()

class UserNotFoundError(Exception):
    """Raised when a requested user does not exist."""

class UserAlreadyExistsError(Exception):
    """Raised when a operation is attempted on a user that already exists that requires the user to not exist."""

def get_connection():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.autocommit = True
    conn.cursor().execute(files("ellinetircd")
    .joinpath("sql", "accounts.sql")
    .read_text(encoding="utf-8"))
    return conn

def hash_password(password: str) -> str:
    """ Slow on purpose, call it with trio.to_thread.run_sync() so the server keeps running meanwhile. """
    return password_hasher.hash(password)

def verify_hash(password_hash: str, password: str) -> bool:
    """ Whether ``password`` gives ``password_hash``. Slow on purpose too. """
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False

def add_user(
    cur: sqlite3.Cursor,
    name: str,
    password: str,
    email: Optional[str] = None,
    *,
    password_hash: Optional[str] = None,
):
    """ Create an account. Give ``password_hash`` (see :func:`hash_password`) if it was hashed already. """
    if does_user_exist(cur, name):
        raise UserAlreadyExistsError
    cur.execute(
        "INSERT INTO accounts (name, password_hash, email, registered_at) VALUES (?, ?, ?, ?)",
        (name, password_hash or hash_password(password), email, int(time.time()))
    )

def does_user_exist(cur: sqlite3.Cursor, name: str) -> bool:
    cur.execute("SELECT 1 FROM accounts WHERE name = ?", (name,))
    return cur.fetchone() is not None

def get_password_hash(cur: sqlite3.Cursor, name: str) -> Optional[str]:
    cur.execute("SELECT password_hash FROM accounts WHERE name = ?", (name,))
    fetch = cur.fetchone()
    if fetch is None:
        return None
    return fetch[0]

def verify_password(cur: sqlite3.Cursor, name: str, password: str) -> bool:
    """
    Whether ``password`` is the password of account ``name``.

    Raises :class:`UserNotFoundError` if there is no such account. A wrong
    password returns False (argon2 raises on a mismatch, which is not
    something callers should have to catch).
    """
    password_hash = get_password_hash(cur, name)
    if password_hash is None:
        raise UserNotFoundError
    return verify_hash(password_hash, password)

def add_bot_user(cur: sqlite3.Cursor, bot_nick: str):
    if not does_user_exist(cur, bot_nick):
        logger.debug("Adding bot user %s", bot_nick)
        # Check if bot password exists
        with open_encrypted("bot_password.enc", "r+", encoding="utf-8") as f:
            password = f.read()
            assert isinstance(password, str)
            if password == "":
                logger.info("Generating bot password")
                password = generate_password()
                f.seek(0)
                f.write(password)
                f.truncate()
        add_user(cur, bot_nick, password)
        logger.debug("Added bot user %s", bot_nick)