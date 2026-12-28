"""All database code lives here, so the rest of the app never touches SQL.

To swap SQLite for another database later, only this file needs to change.
"""

import json
import os
import sqlite3
from collections.abc import Collection
from contextlib import contextmanager
from datetime import timezone

from models import Event

DB_PATH = os.environ.get("BEACON_DB", "telemetry.db")


@contextmanager
def get_conn():
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create the events table if it doesn't exist yet."""
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                schema_version INTEGER NOT NULL,
                device_id      TEXT    NOT NULL,
                event_type     TEXT    NOT NULL,
                sequence       INTEGER NOT NULL,
                timestamp      TEXT    NOT NULL,
                data           TEXT    NOT NULL,
                received_at    TEXT    NOT NULL
                               DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_device ON events (device_id, id)"
        )
        # API keys. Only a hash of each key is stored, never the key itself.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS device_keys (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id   TEXT NOT NULL,
                key_hash    TEXT NOT NULL UNIQUE,
                key_prefix  TEXT NOT NULL,
                created_at  TEXT NOT NULL
                            DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                revoked_at  TEXT
            )
            """
        )
        # People who signed in with GitHub (see accounts.py).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                github_id   INTEGER UNIQUE,
                name        TEXT NOT NULL,
                created_at  TEXT NOT NULL
                            DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        # Signed-in browsers. Only a hash of each session token is stored.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash  TEXT PRIMARY KEY,
                user_id     INTEGER NOT NULL REFERENCES users (id),
                expires_at  TEXT NOT NULL
            )
            """
        )
        _add_owner_columns(conn)


def _add_owner_columns(conn: sqlite3.Connection) -> None:
    """Say who owns each event and key. Older databases do not have these columns yet.

    Empty means no owner: demo events, and anything stored while accounts were off.
    """
    for table in ("events", "device_keys"):
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "user_id" not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users (id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_user ON events (user_id, id)")


def _row_to_dict(row: sqlite3.Row) -> dict:
    item = dict(row)
    item.pop("user_id")        # who owns an event is not part of the public event format
    item["data"] = json.loads(item["data"])
    return item


def save_event(event: Event, user_id: int | None = None) -> int:
    """Store one validated event for its owner and return its new row id."""
    ts = event.timestamp
    if ts.tzinfo is None:  # no timezone given: assume UTC
        ts = ts.replace(tzinfo=timezone.utc)
    ts = ts.astimezone(timezone.utc)

    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO events
                (schema_version, device_id, event_type, sequence, timestamp, data, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.schema_version,
                event.device_id,
                event.event_type,
                event.sequence,
                ts.isoformat(),
                json.dumps(event.data),
                user_id,
            ),
        )
        return cur.lastrowid


def get_event(event_id: int) -> dict | None:
    """Return one stored event by id, or None if it doesn't exist."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    return _row_to_dict(row) if row else None


def get_recent_events(limit: int = 50, device_id: str | None = None,
                      user_id: int | None = None,
                      only_devices: Collection[str] | None = None) -> list[dict]:
    """Return the most recently received events, newest first.

    With user_id, only that user's events. With only_devices, only events from those devices.
    """
    where: list[str] = []
    params: list = []
    if device_id is not None:
        where.append("device_id = ?")
        params.append(device_id)
    if user_id is not None:
        where.append("user_id = ?")
        params.append(user_id)
    if only_devices is not None:
        where.append(f"device_id IN ({','.join('?' * len(only_devices))})")
        params.extend(only_devices)
    query = "SELECT * FROM events"
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()

    return [_row_to_dict(row) for row in rows]


def max_sequence(device_id: str) -> int:
    """The highest sequence number stored for a device, or 0 if it has none."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT MAX(sequence) FROM events WHERE device_id = ?", (device_id,)
        ).fetchone()
    return row[0] or 0


def prune_events(keep: int, device_ids: list[str]) -> int:
    """Keep only the newest `keep` events of the given devices. Returns how many were deleted.

    Events from any other device are never touched.
    """
    if not device_ids:
        return 0
    marks = ",".join("?" * len(device_ids))
    with get_conn() as conn:
        cur = conn.execute(
            f"""
            DELETE FROM events
            WHERE device_id IN ({marks})
              AND id NOT IN (
                  SELECT id FROM events WHERE device_id IN ({marks})
                  ORDER BY id DESC LIMIT ?
              )
            """,
            [*device_ids, *device_ids, keep],
        )
        return cur.rowcount


# ---- API keys ----
def create_key(device_id: str, key_hash: str, key_prefix: str, user_id: int | None = None) -> int:
    """Store the hash of a new key for a user's device and return the key's id."""
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO device_keys (device_id, key_hash, key_prefix, user_id) VALUES (?, ?, ?, ?)",
            (device_id, key_hash, key_prefix, user_id),
        )
        return cur.lastrowid


def find_key(key_hash: str) -> dict | None:
    """The active (not revoked) key with this hash, or None."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, device_id, user_id FROM device_keys WHERE key_hash = ? AND revoked_at IS NULL",
            (key_hash,),
        ).fetchone()
    return dict(row) if row else None


def list_keys() -> list[dict]:
    """Every key, oldest first. The hash is never returned."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, device_id, key_prefix, created_at, revoked_at FROM device_keys ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


def list_user_keys(user_id: int) -> list[dict]:
    """A user's active keys, one for each of their devices, by name. Never the hash."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, device_id, created_at FROM device_keys "
            "WHERE user_id = ? AND revoked_at IS NULL ORDER BY device_id",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def revoke_key(key_id: int, user_id: int | None = None) -> dict | None:
    """Revoke a key. Returns the key's details, or None if there is no such key.

    With user_id, a key that belongs to anyone else counts as no such key.
    Revoking twice is harmless: the original revoke time is kept.
    """
    with get_conn() as conn:
        if user_id is not None and not conn.execute(
            "SELECT 1 FROM device_keys WHERE id = ? AND user_id = ?", (key_id, user_id)
        ).fetchone():
            return None
        conn.execute(
            "UPDATE device_keys SET revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND revoked_at IS NULL",
            (key_id,),
        )
        row = conn.execute(
            "SELECT id, device_id, key_prefix, created_at, revoked_at FROM device_keys WHERE id = ?",
            (key_id,),
        ).fetchone()
    return dict(row) if row else None


def count_active_keys() -> int:
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM device_keys WHERE revoked_at IS NULL"
        ).fetchone()[0]


# ---- users and sessions ----
def save_github_user(github_id: int, name: str) -> int:
    """Add a GitHub user, or update the name of one who came back. Returns the user's id.

    People are matched by GitHub's id number, because a username can be changed
    and then taken by someone else.
    """
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO users (github_id, name) VALUES (?, ?) "
            "ON CONFLICT (github_id) DO UPDATE SET name = excluded.name",
            (github_id, name),
        )
        return conn.execute(
            "SELECT id FROM users WHERE github_id = ?", (github_id,)
        ).fetchone()[0]


def create_session(token_hash: str, user_id: int, days: int) -> None:
    """Store a new session, and clear out sessions that have expired."""
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= strftime('%Y-%m-%dT%H:%M:%fZ', 'now')")
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) "
            "VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?))",
            (token_hash, user_id, f"+{days} days"),
        )


def find_session_user(token_hash: str) -> dict | None:
    """The user this session belongs to, or None if it is unknown or has expired."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT users.id, users.name FROM sessions JOIN users ON users.id = sessions.user_id "
            "WHERE token_hash = ? AND expires_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (token_hash,),
        ).fetchone()
    return dict(row) if row else None


def delete_session(token_hash: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
