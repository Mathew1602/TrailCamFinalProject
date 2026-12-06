"""SQLite storage: detection events and Web Push subscriptions.

Each call opens its own short-lived connection, so any thread can use it.
Timestamps are Unix seconds (float, UTC).
"""
import sqlite3
import time
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            REAL    NOT NULL,
    label         TEXT    NOT NULL,
    conf          REAL,
    source        TEXT    NOT NULL,          -- 'camera' or 'pir'
    zone          TEXT,                      -- FAR / NEAR / BOTH (PIR)
    direction     TEXT,                      -- approaching / leaving (PIR)
    snapshot      TEXT,                      -- file name in data/snapshots
    clip          TEXT,                      -- file name in data/clips
    refined_label TEXT,                      -- SpeciesNet result
    refined_conf  REAL,
    alerted       INTEGER NOT NULL DEFAULT 0, -- deterrent / push fired
    species_status TEXT                      -- SpeciesNet: pending / running / done / error
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint TEXT PRIMARY KEY,
    p256dh   TEXT NOT NULL,
    auth     TEXT NOT NULL,
    created  REAL NOT NULL
);
"""

EVENT_FIELDS = ("ts", "label", "conf", "source", "zone", "direction", "snapshot", "clip",
                "refined_label", "refined_conf", "alerted", "species_status")


@contextmanager
def connect():
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:          # commit on success, roll back on error
            yield conn
    finally:
        conn.close()


def init():
    config.DATA.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(events)")}
        if "species_status" not in cols:          # databases made before SpeciesNet status
            c.execute("ALTER TABLE events ADD COLUMN species_status TEXT")


# ---------- events ----------
def add_event(**fields) -> int:
    fields.setdefault("ts", time.time())
    cols = [k for k in EVENT_FIELDS if k in fields]
    with connect() as c:
        cur = c.execute(f"INSERT INTO events ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [fields[k] for k in cols])
        return cur.lastrowid


def update_event(event_id: int, **fields):
    cols = [k for k in EVENT_FIELDS if k in fields]
    if not cols:
        return
    with connect() as c:
        c.execute(f"UPDATE events SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?",
                  [fields[k] for k in cols] + [event_id])


def get_event(event_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None


def list_events(limit=50, offset=0, label=None) -> list[dict]:
    sql, args = "SELECT * FROM events", []
    if label:
        sql += " WHERE label = ? OR refined_label = ?"
        args += [label, label]
    sql += " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?"
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args + [limit, offset])]


def count_events(label=None) -> int:
    sql, args = "SELECT COUNT(*) FROM events", []
    if label:
        sql += " WHERE label = ? OR refined_label = ?"
        args += [label, label]
    with connect() as c:
        return c.execute(sql, args).fetchone()[0]


def labels() -> list[str]:
    """Distinct labels seen so far (for the gallery filter)."""
    with connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT label FROM events ORDER BY label")]


def delete_event(event_id: int) -> dict | None:
    """Delete the row and return it (so the caller can remove its files)."""
    with connect() as c:
        row = c.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if row:
            c.execute("DELETE FROM events WHERE id = ?", (event_id,))
        return dict(row) if row else None


def delete_all_events() -> list[dict]:
    """Delete every event row and return them (so the caller can remove their files)."""
    with connect() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM events")]
        c.execute("DELETE FROM events")
        return rows


def events_before(ts: float) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM events WHERE ts < ? ORDER BY ts", (ts,))]


def oldest_events(n=20) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM events ORDER BY ts LIMIT ?", (n,))]


def pending_species() -> list[int]:
    """Events waiting for SpeciesNet, oldest first ('running' = cut off by a restart)."""
    with connect() as c:
        return [r[0] for r in c.execute(
            "SELECT id FROM events WHERE species_status IN ('pending', 'running') ORDER BY ts, id")]


def count_species(*statuses: str) -> int:
    with connect() as c:
        return c.execute(f"SELECT COUNT(*) FROM events WHERE species_status IN ({', '.join('?' * len(statuses))})",
                         statuses).fetchone()[0]


# ---------- push subscriptions ----------
def add_subscription(endpoint: str, p256dh: str, auth: str):
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO push_subscriptions VALUES (?, ?, ?, ?)",
                  (endpoint, p256dh, auth, time.time()))


def list_subscriptions() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM push_subscriptions")]


def delete_subscription(endpoint: str):
    with connect() as c:
        c.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))


def clear_clip(name: str) -> list[int]:
    """The clip file was deleted: unset it on every event that used it. Returns their ids."""
    with connect() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM events WHERE clip = ?", (name,))]
        c.execute("UPDATE events SET clip = NULL WHERE clip = ?", (name,))
        return ids


# ---------- files ----------
def file_in_use(column: str, name: str) -> bool:
    """True if any event still points at this snapshot/clip file."""
    if column not in ("snapshot", "clip"):
        raise ValueError(column)
    with connect() as c:
        return c.execute(f"SELECT 1 FROM events WHERE {column} = ? LIMIT 1", (name,)).fetchone() is not None


def files(column: str) -> list[str]:
    if column not in ("snapshot", "clip"):
        raise ValueError(column)
    with connect() as c:
        return [r[0] for r in c.execute(f"SELECT DISTINCT {column} FROM events WHERE {column} IS NOT NULL")]
