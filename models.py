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
    db.commit()


def now():
    return datetime.utcnow().isoformat()


def now_plus(**kwargs):
    return (datetime.utcnow() + timedelta(**kwargs)).isoformat()
