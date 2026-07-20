import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

DB_PATH = Path(__file__).parent / "mesh-hub.db"


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


db = get_db()


def _ensure_column(table, col, decl):
    cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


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
    db.execute("""
        CREATE TABLE IF NOT EXISTS emcomm_incident (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            incident_name TEXT DEFAULT '',
            op_period TEXT DEFAULT '',
            position TEXT DEFAULT '',
            tactical_callsign TEXT DEFAULT ''
        )
    """)
    db.execute("INSERT OR IGNORE INTO emcomm_incident (id, incident_name, op_period, position, tactical_callsign) VALUES (1, '', '', '', '')")
    db.execute("""
        CREATE TABLE IF NOT EXISTS emcomm_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            entry TEXT,
            logged_by TEXT
        )
    """)
    # photo/audio-note capture (Phase 2b follow-up) — ALTER TABLE since emcomm_log
    # already exists in production with rows in it, same pattern as wx_reading below.
    _ensure_column("emcomm_log", "photo_path", "TEXT")
    _ensure_column("emcomm_log", "audio_path", "TEXT")
    db.execute("""
        CREATE TABLE IF NOT EXISTS emcomm_message (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            msg_to TEXT,
            msg_from TEXT,
            subject TEXT,
            body TEXT,
            status TEXT DEFAULT 'sent',
            status_ts TEXT,
            logged_by TEXT
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS sc_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            station_call TEXT DEFAULT '',
            station_grid TEXT DEFAULT ''
        )
    """)
    db.execute("INSERT OR IGNORE INTO sc_settings (id, station_call, station_grid) VALUES (1, '', '')")
    db.execute("""
        CREATE TABLE IF NOT EXISTS sc_qso (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            satellite TEXT,
            callsign TEXT,
            my_grid TEXT,
            their_grid TEXT,
            mode TEXT,
            notes TEXT,
            logged_by TEXT
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS sc_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS wx_reading (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            temp_f REAL,
            humidity REAL,
            pressure_mb REAL,
            wind_dir REAL,
            wind_speed REAL,
            gust REAL,
            rain_1h REAL,
            rain_24h REAL,
            rain_midnight REAL,
            source TEXT DEFAULT 'manual',
            logged_by TEXT
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_wx_reading_ts ON wx_reading (ts)")
    # source_id (callsign/sensor id) + tier (trust tier, 0=official..3=derived) added
    # post-launch to fold in the recovered pre-crash multi-source design — ALTER TABLE
    # since the table already exists in production with rows in it.
    _ensure_column("wx_reading", "source_id", "TEXT")
    _ensure_column("wx_reading", "tier", "INTEGER")
    # AS3935 lightning detector fields — added post-launch alongside the Arduino
    # Nano sensor ingest, same ALTER TABLE migration pattern as source_id/tier.
    _ensure_column("wx_reading", "lightning_dist_km", "REAL")
    _ensure_column("wx_reading", "lightning_strikes", "INTEGER")
    db.execute("""
        CREATE TABLE IF NOT EXISTS wx_hourly (
            hour_ts TEXT PRIMARY KEY,
            sample_count INTEGER,
            avg_temp_f REAL,
            avg_humidity REAL,
            avg_pressure_mb REAL,
            avg_wind_speed REAL,
            max_gust REAL,
            max_rain_1h REAL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS wx_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS wx_climatology (
            month INTEGER,
            day INTEGER,
            tavg_normal_f REAL,
            tmax_normal_f REAL,
            tmin_normal_f REAL,
            PRIMARY KEY (month, day)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS aprs_packets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            callsign TEXT,
            direction TEXT,
            packet_type TEXT,
            comment TEXT,
            path TEXT,
            raw_line TEXT,
            raw_parsed TEXT,
            received_at TEXT
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_aprs_packets_callsign ON aprs_packets (callsign)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_aprs_packets_received_at ON aprs_packets (received_at)")
    _ensure_column("aprs_packets", "lat", "REAL")
    _ensure_column("aprs_packets", "lon", "REAL")
    # addressee + msg_num (Phase 8 ack-tracking follow-up) — the {NNN} sequence
    # number and message/ack destination were previously parsed then discarded;
    # needed to correlate a message with its matching ack/rej.
    _ensure_column("aprs_packets", "addressee", "TEXT")
    _ensure_column("aprs_packets", "msg_num", "TEXT")
    db.execute("""
        CREATE TABLE IF NOT EXISTS sms_message (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            direction TEXT,
            phone TEXT,
            body TEXT,
            status TEXT DEFAULT 'received',
            status_ts TEXT,
            logged_by TEXT
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_sms_message_ts ON sms_message (ts)")
    # Captured at inject-time so the RunOnSent hook (data/gobox-sms-sent.sh) can
    # correlate the gammu spool file it's handed back to the row that queued it.
    _ensure_column("sms_message", "spool_file", "TEXT")
    # Phase 4.4 — raw provider text (METAR/TAF pulled over SMS, see wx_sms.py).
    # Kept separate from wx_reading: a TAF is a multi-period forecast, not a
    # single point-in-time reading, and the raw text is worth keeping for
    # display/debugging even for METAR, which does also get fused into
    # wx_reading (tier=0) for the Zambretti/forecast pipeline.
    db.execute("""
        CREATE TABLE IF NOT EXISTS wx_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            kind TEXT,
            station TEXT,
            raw_text TEXT,
            parsed_json TEXT
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS idx_wx_products_ts ON wx_products (ts)")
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
