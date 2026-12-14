-- name: schema
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    email TEXT,
    registered_at INTEGER NOT NULL
);

-- name: exists
SELECT 1 FROM accounts WHERE name = ?;

-- name: get
SELECT name, password_hash FROM accounts WHERE name = ?;

-- name: add
INSERT INTO accounts (name, password_hash, email, registered_at) VALUES (?, ?, ?, ?);

-- name: set_hash
UPDATE accounts SET password_hash = ? WHERE name = ?;

-- name: delete
DELETE FROM accounts WHERE name = ?;

-- name: info
SELECT name, email, registered_at FROM accounts WHERE name = ?;

-- name: set_email
UPDATE accounts SET email = ? WHERE name = ?;

-- name: count
SELECT COUNT(*) FROM accounts;
