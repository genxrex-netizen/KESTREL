import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

DB_PATH = Path(__file__).parent / "mesh-hub.db"


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


db = get_db()


def init_db():
    db.execute("""
        CREATE TABLE IF NOT EXISTS trusted_codes (
            code TEXT PRIMARY KEY,
            issued_at TEXT,
            expires_at TEXT,
            device_label TEXT,
            revoked INTEGER DEFAULT 0
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS activity_state (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    db.execute("INSERT OR IGNORE INTO activity_state (key, value) VALUES ('mode', 'none')")
    db.execute("""
        CREATE TABLE IF NOT EXISTS fd_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            station_call TEXT DEFAULT '',
            station_class TEXT DEFAULT '',
            station_section TEXT DEFAULT ''
        )
    """)
    db.execute("INSERT OR IGNORE INTO fd_settings (id, station_call, station_class, station_section) VALUES (1, '', '', '')")
    db.execute("""
        CREATE TABLE IF NOT EXISTS fd_qso (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            callsign TEXT,
            band TEXT,
            mode TEXT,
            mode_category TEXT,
            their_class TEXT,
            their_section TEXT,
            points INTEGER,
            is_dupe INTEGER DEFAULT 0,
            logged_by TEXT
        )
    """)
    db.commit()


def now():
    return datetime.utcnow().isoformat()


def now_plus(**kwargs):
    return (datetime.utcnow() + timedelta(**kwargs)).isoformat()


def get_state(key, default=None):
    row = db.execute("SELECT value FROM activity_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_state(key, value):
    db.execute(
        "INSERT INTO activity_state (key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    db.commit()
