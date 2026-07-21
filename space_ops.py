#!/usr/bin/env python3
"""
Phase 5 — Space Ops DB + Enhanced Pass Prediction + Sky Scan API.

space_ops.db (separate from mesh-hub.db):
  satellites   — curated bird catalog (name, norad_id, notes)
  transponders — frequency/channel matrix per satellite
  ephemeris    — raw TLE lines + fetch timestamp
  passes       — precomputed 24h pass schedule (rebuilt on TLE refresh)
  doppler      — per-pass Doppler lookup table (60s resolution)

Sky Scan API serves the Pi Zero companion: target data, station position,
current active target for the steer-to-target guidance loop.
"""
import hashlib
import json
import math
import sqlite3
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from skyfield.api import load, wgs84, Star
from skyfield import almanac

from config import STATION_GRID, STATION_ELEV_M

SCRIPT_DIR = Path(__file__).resolve().parent
SPACE_DATA_DIR = SCRIPT_DIR / "space_data"
SPACE_DATA_DIR.mkdir(exist_ok=True)

DB_PATH = SCRIPT_DIR / "space_ops.db"
SPEED_OF_LIGHT = 299792458.0  # m/s

TLE_SOURCES = {
    "stations.txt": "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
    "amateur.txt":  "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
    "weather.txt":  "https://celestrak.org/NORAD/elements/gp.php?GROUP=weather&FORMAT=tle",
}

DEFAULT_SATELLITES = [
    {"name": "ISS (ZARYA)",         "norad_id": 25544, "notes": "Crossband rptr 145.990↑(67Hz)/437.800↓; APRS 145.825; SSTV 145.800"},
    {"name": "SAUDISAT 1C (SO-50)", "norad_id": 27607, "notes": "Uplink 145.850 FM(67Hz arms 10min), downlink 436.795 FM"},
    {"name": "FOX-1A (AO-85)",      "norad_id": 40967, "notes": "Uplink 435.180 FM(67Hz), downlink 145.980 FM"},
    {"name": "RADFXSAT (FOX-1B)",   "norad_id": 43017, "notes": "Uplink 435.250 FM(67Hz), downlink 145.960 FM"},
    {"name": "FOX-1CLIFF (AO-95)",  "norad_id": 43770, "notes": "Uplink 435.250 FM(67Hz), downlink 145.880 FM"},
    {"name": "NOAA 18",             "norad_id": 28654, "notes": "APT 137.9125 MHz FM"},
    {"name": "NOAA 19",             "norad_id": 33591, "notes": "APT 137.1000 MHz FM"},
    {"name": "NOAA 15",             "norad_id": 25338, "notes": "APT 137.6200 MHz FM"},
]

DEFAULT_TRANSPONDERS = [
    {"satellite_name": "ISS (ZARYA)",         "label": "Voice rptr",      "downlink_mhz":  437.800, "uplink_mhz":  145.990, "ctcss_hz":  67.0, "mode": "FM"},
    {"satellite_name": "ISS (ZARYA)",         "label": "APRS",            "downlink_mhz":  145.825, "uplink_mhz":  145.825, "ctcss_hz":  None, "mode": "AX.25"},
    {"satellite_name": "ISS (ZARYA)",         "label": "SSTV",            "downlink_mhz":  145.800, "uplink_mhz":  None,    "ctcss_hz":  None, "mode": "SSTV"},
    {"satellite_name": "SAUDISAT 1C (SO-50)", "label": "Voice",           "downlink_mhz":  436.795, "uplink_mhz":  145.850, "ctcss_hz":  67.0, "mode": "FM"},
    {"satellite_name": "FOX-1A (AO-85)",      "label": "Voice",           "downlink_mhz":  145.980, "uplink_mhz":  435.180, "ctcss_hz":  67.0, "mode": "FM"},
    {"satellite_name": "RADFXSAT (FOX-1B)",   "label": "Voice",           "downlink_mhz":  145.960, "uplink_mhz":  435.250, "ctcss_hz":  67.0, "mode": "FM"},
    {"satellite_name": "FOX-1CLIFF (AO-95)",  "label": "Voice",           "downlink_mhz":  145.880, "uplink_mhz":  435.250, "ctcss_hz":  67.0, "mode": "FM"},
    {"satellite_name": "NOAA 18",             "label": "APT",             "downlink_mhz":  137.9125, "uplink_mhz": None,    "ctcss_hz":  None, "mode": "APT"},
    {"satellite_name": "NOAA 19",             "label": "APT",             "downlink_mhz":  137.1000, "uplink_mhz": None,    "ctcss_hz":  None, "mode": "APT"},
    {"satellite_name": "NOAA 15",             "label": "APT",             "downlink_mhz":  137.6200, "uplink_mhz": None,    "ctcss_hz":  None, "mode": "APT"},
]

TLE_STALE_DAYS = 7
SCHEMA = """
CREATE TABLE IF NOT EXISTS satellites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    norad_id INTEGER,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS transponders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    satellite_name TEXT NOT NULL,
    label TEXT,
    downlink_mhz REAL,
    uplink_mhz REAL,
    ctcss_hz REAL,
    mode TEXT,
    FOREIGN KEY (satellite_name) REFERENCES satellites(name)
);

CREATE TABLE IF NOT EXISTS ephemeris (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    norad_id INTEGER NOT NULL,
    tle_line1 TEXT NOT NULL,
    tle_line2 TEXT NOT NULL,
    source_file TEXT,
    fetched_at TEXT NOT NULL,
    UNIQUE(norad_id)
);

CREATE TABLE IF NOT EXISTS passes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    satellite_name TEXT NOT NULL,
    aos TEXT NOT NULL,
    los TEXT NOT NULL,
    tca TEXT,
    max_el REAL,
    aos_az REAL,
    los_az REAL,
    duration_min REAL,
    computed_at TEXT NOT NULL,
    FOREIGN KEY (satellite_name) REFERENCES satellites(name)
);

CREATE TABLE IF NOT EXISTS doppler (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pass_id INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    el REAL,
    az REAL,
    downlink_nominal_mhz REAL,
    uplink_nominal_mhz REAL,
    downlink_shifted_mhz REAL,
    uplink_shifted_mhz REAL,
    FOREIGN KEY (pass_id) REFERENCES passes(id)
);

CREATE INDEX IF NOT EXISTS idx_passes_aos ON passes(aos);
CREATE INDEX IF NOT EXISTS idx_passes_sat  ON passes(satellite_name);
CREATE INDEX IF NOT EXISTS idx_doppler_pass ON doppler(pass_id);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_db = None


def db():
    global _db
    if _db is None:
        _db = sqlite3.connect(str(DB_PATH))
        _db.row_factory = sqlite3.Row
        _db.executescript(SCHEMA)
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute("PRAGMA foreign_keys=ON")
        _db.commit()
    return _db


def _now():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 5.1  Database seed + TLE sync
# ---------------------------------------------------------------------------

def seed_satellites():
    d = db()
    for sat in DEFAULT_SATELLITES:
        d.execute(
            "INSERT OR IGNORE INTO satellites (name, norad_id, notes) VALUES (?,?,?)",
            (sat["name"], sat["norad_id"], sat["notes"]),
        )
    for xp in DEFAULT_TRANSPONDERS:
        d.execute(
            "INSERT OR IGNORE INTO transponders (satellite_name, label, downlink_mhz, uplink_mhz, ctcss_hz, mode) "
            "VALUES (?,?,?,?,?,?)",
            (xp["satellite_name"], xp["label"], xp["downlink_mhz"], xp["uplink_mhz"], xp["ctcss_hz"], xp["mode"]),
        )
    d.commit()


def _parse_tles(text):
    lines = text.strip().splitlines()
    pairs = []
    i = 0
    while i + 1 < len(lines):
        l1 = lines[i].strip()
        l2 = lines[i + 1].strip()
        if l1.startswith("1 ") and l2.startswith("2 "):
            # TLE line 1 field 1 is "NNNNNU" where N=digits, U/L=classification.
            # Strip the suffix letter for the integer NORAD ID.
            norad_str = l1.split()[1]
            digits = "".join(c for c in norad_str if c.isdigit())
            if not digits:
                i += 1
                continue
            norad = int(digits)
            pairs.append((norad, l1, l2))
            i += 2
        else:
            i += 1
    return pairs


def fetch_tles():
    d = db()
    fetched_any = False
    for fname, url in TLE_SOURCES.items():
        tmp_path = SPACE_DATA_DIR / (fname + ".tmp")
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            if not r.text.strip():
                continue
            pairs = _parse_tles(r.text)
            if not pairs:
                continue
            now_ts = _now()
            for norad, l1, l2 in pairs:
                d.execute(
                    "INSERT OR REPLACE INTO ephemeris (norad_id, tle_line1, tle_line2, source_file, fetched_at) "
                    "VALUES (?,?,?,?,?)",
                    (norad, l1, l2, fname, now_ts),
                )
            # Also save raw TLE file for skyfield compatibility
            SPACE_DATA_DIR.mkdir(exist_ok=True)
            (SPACE_DATA_DIR / fname).write_text(r.text)
            fetched_any = True
            d.commit()
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
    if fetched_any:
        d.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('tle_fetched_at', ?)", (_now(),)
        )
        d.commit()
        rebuild_passes()  # fresh TLEs → fresh pass schedule
    return fetched_any


def tle_status():
    d = db()
    row = d.execute("SELECT value FROM meta WHERE key='tle_fetched_at'").fetchone()
    fetched_at = row["value"] if row else None
    stale = True
    if fetched_at:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(fetched_at)
        stale = age > timedelta(days=TLE_STALE_DAYS)
    return {"fetched_at": fetched_at, "stale": stale}


def get_satellite_ephemeris(satellite_name):
    d = db()
    sat = d.execute("SELECT norad_id FROM satellites WHERE name=?", (satellite_name,)).fetchone()
    if not sat:
        return None
    row = d.execute("SELECT * FROM ephemeris WHERE norad_id=?", (sat["norad_id"],)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Station position
# ---------------------------------------------------------------------------

def grid_to_latlon(grid):
    grid = grid.strip().upper()
    a = ord('A')
    lon = (ord(grid[0]) - a) * 20 - 180
    lat = (ord(grid[1]) - a) * 10 - 90
    lon += int(grid[2]) * 2
    lat += int(grid[3]) * 1
    if len(grid) >= 6:
        lon += (ord(grid[4].lower()) - ord('a')) * (2 / 24) + (1 / 24)
        lat += (ord(grid[5].lower()) - ord('a')) * (1 / 24) + (0.5 / 24)
    else:
        lon += 1
        lat += 0.5
    return lat, lon


def station_position():
    lat, lon = grid_to_latlon(STATION_GRID)
    return {"lat": lat, "lon": lon, "elev_m": STATION_ELEV_M, "grid": STATION_GRID}


def _observer():
    pos = station_position()
    return wgs84.latlon(pos["lat"], pos["lon"], elevation_m=pos["elev_m"])


# Skyfield cached singletons
_ts = None
_eph = None


def _timescale():
    global _ts
    if _ts is None:
        _ts = load.timescale(builtin=True)
    return _ts


def _ephemeris():
    global _eph
    if _eph is None:
        _eph = load(str(SPACE_DATA_DIR / "de421.bsp"))
    return _eph


def _load_tle_sats():
    sats = {}
    for fname in TLE_SOURCES:
        path = SPACE_DATA_DIR / fname
        if path.exists():
            try:
                for sat in load.tle_file(str(path)):
                    sats[sat.name] = sat
            except Exception:
                continue
    return sats


# ---------------------------------------------------------------------------
# 5.2  Pass prediction + Doppler tables
# ---------------------------------------------------------------------------

def rebuild_passes(hours_ahead=48, min_el=10.0):
    d = db()
    sats = _load_tle_sats()
    ts = _timescale()
    topos = _observer()
    t0 = ts.now()
    t1 = ts.tt_jd(t0.tt + hours_ahead / 24.0)

    d.execute("DELETE FROM doppler")
    d.execute("DELETE FROM passes")
    d.commit()

    satellite_rows = d.execute("SELECT name, norad_id FROM satellites").fetchall()
    computed = _now()
    inserted = 0

    for sat_row in satellite_rows:
        sat = sats.get(sat_row["name"])
        if not sat:
            continue

        try:
            times, events = sat.find_events(topos, t0, t1, altitude_degrees=min_el)
        except Exception:
            continue

        current = {}
        for t, e in zip(times, events):
            if e == 0:  # rise
                alt, az, _ = (sat - topos).at(t).altaz()
                current = {
                    "satellite_name": sat_row["name"],
                    "aos": t.utc_iso(),
                    "aos_az": round(float(az.degrees), 1),
                }
            elif e == 1 and current:  # culminate
                alt, az, _ = (sat - topos).at(t).altaz()
                current["tca"] = t.utc_iso()
                current["max_el"] = round(float(alt.degrees), 1)
            elif e == 2 and current.get("aos"):  # set
                alt, az, _ = (sat - topos).at(t).altaz()
                current["los"] = t.utc_iso()
                current["los_az"] = round(float(az.degrees), 1)
                aos_dt = datetime.fromisoformat(current["aos"])
                los_dt = datetime.fromisoformat(current["los"])
                current["duration_min"] = round((los_dt - aos_dt).total_seconds() / 60, 1)
                current["computed_at"] = computed

                cur = d.execute(
                    "INSERT INTO passes (satellite_name, aos, los, tca, max_el, aos_az, los_az, duration_min, computed_at) "
                    "VALUES (:satellite_name, :aos, :los, :tca, :max_el, :aos_az, :los_az, :duration_min, :computed_at)",
                    current,
                )
                pass_id = cur.lastrowid

                _build_doppler(d, pass_id, sat, topos, current["aos"], current["los"], ts, sat_row)
                inserted += 1
                current = {}

    d.commit()
    return inserted


def _build_doppler(d, pass_id, sat, topos, aos_iso, los_iso, ts, sat_row):
    """Generate 60-second resolution Doppler lookup for this pass."""
    transponders = d.execute(
        "SELECT label, downlink_mhz, uplink_mhz FROM transponders WHERE satellite_name=?",
        (sat_row["name"],),
    ).fetchall()

    if not transponders:
        return

    aos_dt = datetime.fromisoformat(aos_iso)
    los_dt = datetime.fromisoformat(los_iso)

    # Step through pass at 60s intervals
    step = timedelta(seconds=60)
    t = aos_dt
    batch = []
    while t <= los_dt:
        t_sky = ts.utc(t.year, t.month, t.day, t.hour, t.minute, t.second)
        diff = sat - topos
        try:
            alt, az, dist = diff.at(t_sky).altaz()
            el = float(alt.degrees)
            az_val = float(az.degrees)

            # Relative velocity for Doppler — use finite difference
            t2_sky = ts.utc(t.year, t.month, t.day, t.hour, t.minute, t.second + 1)
            alt2, az2, dist2 = diff.at(t2_sky).altaz()
            range_rate = (float(dist2.km) - float(dist.km)) * 1000.0  # m/s

            # Apply Doppler to each transponder frequency
            for xp in transponders:
                dl = xp["downlink_mhz"]
                ul = xp["uplink_mhz"]
                dl_shift = round(dl * (1 - range_rate / SPEED_OF_LIGHT), 5) if dl else None
                ul_shift = round(ul * (1 - range_rate / SPEED_OF_LIGHT), 5) if ul else None
                batch.append((
                    pass_id, t.isoformat(), round(el, 1), round(az_val, 1),
                    dl, ul, dl_shift, ul_shift,
                ))
        except Exception:
            pass
        t += step

    if batch:
        d.executemany(
            "INSERT INTO doppler (pass_id, timestamp, el, az, downlink_nominal_mhz, uplink_nominal_mhz, "
            "downlink_shifted_mhz, uplink_shifted_mhz) "
            "VALUES (?,?,?,?,?,?,?,?)",
            batch,
        )


def get_passes(satellite_name=None, hours_ahead=24, min_el=10.0):
    d = db()
    cutoff = (datetime.now(timezone.utc) + timedelta(hours=hours_ahead)).isoformat()

    if satellite_name:
        rows = d.execute(
            "SELECT * FROM passes WHERE satellite_name=? AND aos >= ? AND aos <= ? ORDER BY aos",
            (satellite_name, _now(), cutoff),
        ).fetchall()
    else:
        rows = d.execute(
            "SELECT * FROM passes WHERE aos >= ? AND aos <= ? ORDER BY aos",
            (_now(), cutoff),
        ).fetchall()

    result = []
    for row in rows:
        p = dict(row)
        p["transponders"] = [
            dict(r) for r in d.execute(
                "SELECT label, downlink_mhz, uplink_mhz, ctcss_hz, mode FROM transponders "
                "WHERE satellite_name=?",
                (row["satellite_name"],),
            ).fetchall()
        ]
        result.append(p)
    return result


def get_pass_with_doppler(pass_id):
    d = db()
    p = d.execute("SELECT * FROM passes WHERE id=?", (pass_id,)).fetchone()
    if not p:
        return None
    result = dict(p)
    doppler_rows = d.execute(
        "SELECT * FROM doppler WHERE pass_id=? ORDER BY timestamp", (pass_id,)
    ).fetchall()
    result["doppler"] = [dict(r) for r in doppler_rows]
    result["transponders"] = [
        dict(r) for r in d.execute(
            "SELECT label, downlink_mhz, uplink_mhz, ctcss_hz, mode FROM transponders "
            "WHERE satellite_name=?",
            (p["satellite_name"],),
        ).fetchall()
    ]
    return result


# ---------------------------------------------------------------------------
# Polar plot — SVG sky map for web UI
# ---------------------------------------------------------------------------

def _azel_to_svg(az_deg, el_deg, size=280):
    """Convert azimuth/elevation to SVG x,y on a polar plot.
    Center = zenith (el=90). Edge = horizon (el=0).
    """
    r = (90.0 - el_deg) / 90.0 * (size / 2 - 20)
    rad = math.radians(az_deg - 90)  # 0° = top, going clockwise
    x = size / 2 + r * math.cos(rad)
    y = size / 2 + r * math.sin(rad)
    return x, y


def polar_plot_svg(passes, size=280):
    """Generate a polar plot SVG showing satellite tracks for current passes."""
    cx = size / 2
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}">',
        f'<rect width="{size}" height="{size}" fill="#0d1117"/>',
    ]

    # Elevation rings
    for el in [30, 60]:
        r = (90 - el) / 90 * (size / 2 - 20)
        lines.append(
            f'<circle cx="{cx}" cy="{cx}" r="{r:.1f}" fill="none" '
            f'stroke="#21262d" stroke-width="0.5"/>'
        )

    # Cardinal labels
    for az, label in [(0, "N"), (90, "E"), (180, "S"), (270, "W")]:
        x, y = _azel_to_svg(az, 5, size)
        lines.append(
            f'<text x="{x:.0f}" y="{y:.0f}" fill="#484f58" font-size="9" '
            f'font-family="monospace" text-anchor="middle" dominant-baseline="middle">{label}</text>'
        )

    # Center dot
    lines.append(f'<circle cx="{cx}" cy="{cx}" r="2" fill="#30363d"/>')

    # Satellite tracks
    colors = ["#58a6ff", "#3fb950", "#d2a8ff", "#f0883e", "#f85149", "#79c0ff"]
    passes_by_sat = {}
    for p in passes:
        passes_by_sat.setdefault(p["satellite_name"], []).append(p)

    color_idx = 0
    for sat_name, sat_passes in passes_by_sat.items():
        color = colors[color_idx % len(colors)]
        for p in sat_passes:
            # Draw arc from AOS to LOS through max-el
            xs_aos, ys_aos = _azel_to_svg(p["aos_az"] or 0, 0, size)
            xs_los, ys_los = _azel_to_svg(p["los_az"] or 0, 0, size)
            xs_peak, ys_peak = _azel_to_svg(p["aos_az"] or 0, p["max_el"] or 0, size)

            # Simple quadratic bezier through peak
            d = (f"M{xs_aos:.0f},{ys_aos:.0f} "
                 f"Q{xs_peak:.0f},{ys_peak:.0f} {xs_los:.0f},{ys_los:.0f}")
            lines.append(
                f'<path d="{d}" fill="none" stroke="{color}" '
                f'stroke-width="1.2" opacity="0.7">'
                f'<title>{sat_name}: {p["aos"][:16]} @ {p["max_el"]}°</title></path>'
            )

        # Legend entry
        ly = 16 + color_idx * 14
        lines.append(
            f'<rect x="8" y="{ly}" width="10" height="3" fill="{color}" rx="1"/>'
        )
        short_name = sat_name.split("(")[0].strip()[:18]
        lines.append(
            f'<text x="22" y="{ly + 3}" fill="#8b949e" font-size="9" '
            f'font-family="monospace">{short_name}</text>'
        )
        color_idx += 1

    lines.append("</svg>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Moon (shared with spacecomms for backward compat)
# ---------------------------------------------------------------------------

def moon_now():
    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    t = ts.now()
    astrometric = (eph['earth'] + topos).at(t).observe(eph['moon']).apparent()
    alt, az, dist = astrometric.altaz()
    return {
        "az": round(float(az.degrees), 1),
        "el": round(float(alt.degrees), 1),
        "range_km": round(float(dist.km), 0),
        "up": bool(alt.degrees > 0),
    }


def moon_windows(days_ahead=3, min_el=10.0):
    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    t0 = ts.now()
    t1 = ts.tt_jd(t0.tt + days_ahead)
    f = almanac.risings_and_settings(eph, eph['moon'], topos, horizon_degrees=min_el)
    times, events = almanac.find_discrete(t0, t1, f)
    windows = []
    start = t0.utc_iso() if f(t0) else None
    for t, e in zip(times, events):
        if e:
            start = t.utc_iso()
        elif start:
            windows.append({"start": start, "end": t.utc_iso()})
            start = None
    if start:
        windows.append({"start": start, "end": t1.utc_iso(), "ongoing": True})
    return windows


# ---------------------------------------------------------------------------
# Sky Scan API — serves the Pi Zero companion
# ---------------------------------------------------------------------------

def skyscan_status():
    """Current state the Pi Zero polls to decide what to track."""
    status = tle_status()
    station = station_position()
    upcoming = get_passes(hours_ahead=24)
    # Pick the next pass that hasn't started yet as the "active" target
    active = None
    now_ts = _now()
    for p in upcoming:
        if p["aos"] > now_ts:
            active = p
            break
    return {
        "station": station,
        "tle_stale": status["stale"],
        "tle_fetched_at": status["fetched_at"],
        "active_target": active,
        "upcoming_passes": [p for p in upcoming if p["aos"] > now_ts][:10],
        "moon": moon_now(),
    }


def skyscan_target(pass_id):
    """Full target data for the steer-to-target guidance loop."""
    return get_pass_with_doppler(pass_id)


# ---------------------------------------------------------------------------
# 5.5  Astronomy Engine — planets, stars, constellations, reverse-ID
# ---------------------------------------------------------------------------

BRIGHT_STARS_PATH = SPACE_DATA_DIR / "bright_stars.csv"
CONSTELLATION_ZIP_PATH = SPACE_DATA_DIR / "constellations.zip"

_PLANET_KEY_MAP = {
    "Sun": "sun",
    "Moon": "moon",
    "Mercury": "mercury",
    "Venus": "venus",
    "Mars": "mars",
    "Jupiter": "jupiter barycenter",
    "Saturn": "saturn barycenter",
    "Uranus": "uranus barycenter",
    "Neptune": "neptune barycenter",
}

_CONSTELLATION_NAME = {
    "And": "Andromeda", "Ant": "Antlia", "Aps": "Apus", "Aqr": "Aquarius",
    "Aql": "Aquila", "Ara": "Ara", "Ari": "Aries", "Aur": "Auriga",
    "Boo": "Bootes", "Cae": "Caelum", "Cam": "Camelopardalis", "Cnc": "Cancer",
    "CVn": "Canes Venatici", "CMa": "Canis Major", "CMi": "Canis Minor",
    "Cap": "Capricornus", "Car": "Carina", "Cas": "Cassiopeia", "Cen": "Centaurus",
    "Cep": "Cepheus", "Cet": "Cetus", "Cha": "Chamaeleon", "Cir": "Circinus",
    "Col": "Columba", "Com": "Coma Berenices", "CrA": "Corona Australis",
    "CrB": "Corona Borealis", "Crv": "Corvus", "Crt": "Crater", "Cru": "Crux",
    "Cyg": "Cygnus", "Del": "Delphinus", "Dor": "Dorado", "Dra": "Draco",
    "Equ": "Equuleus", "Eri": "Eridanus", "For": "Fornax", "Gem": "Gemini",
    "Gru": "Grus", "Her": "Hercules", "Hor": "Horologium", "Hya": "Hydra",
    "Hyi": "Hydrus", "Ind": "Indus", "Lac": "Lacerta", "Leo": "Leo",
    "LMi": "Leo Minor", "Lep": "Lepus", "Lib": "Libra", "Lup": "Lupus",
    "Lyn": "Lynx", "Lyr": "Lyra", "Men": "Mensa", "Mic": "Microscopium",
    "Mon": "Monoceros", "Mus": "Musca", "Nor": "Norma", "Oct": "Octans",
    "Oph": "Ophiuchus", "Ori": "Orion", "Pav": "Pavo", "Peg": "Pegasus",
    "Per": "Perseus", "Phe": "Phoenix", "Pic": "Pictor", "Psc": "Pisces",
    "PsA": "Piscis Austrinus", "Pup": "Puppis", "Pyx": "Pyxis", "Ret": "Reticulum",
    "Sge": "Sagitta", "Sgr": "Sagittarius", "Sco": "Scorpius", "Scl": "Sculptor",
    "Sct": "Scutum", "Ser": "Serpens", "Sex": "Sextans", "Tau": "Taurus",
    "Tel": "Telescopium", "Tri": "Triangulum", "TrA": "Triangulum Australe",
    "Tuc": "Tucana", "UMa": "Ursa Major", "UMi": "Ursa Minor", "Vel": "Vela",
    "Vir": "Virgo", "Vol": "Volans", "Vul": "Vulpecula",
}

_constellation_boundaries_cache = None


def _load_bright_stars():
    stars = []
    if not BRIGHT_STARS_PATH.exists():
        return stars
    import csv
    with open(BRIGHT_STARS_PATH) as f:
        for row in csv.DictReader(f):
            stars.append({
                "name": row["name"],
                "bayer": row.get("bayer", ""),
                "ra_hours": float(row["ra_hours"]),
                "dec_deg": float(row["dec_deg"]),
                "mag": float(row["mag"]),
                "constellation": row["constellation"],
            })
    return stars


def _download_constellations():
    if CONSTELLATION_ZIP_PATH.exists():
        return
    url = "https://github.com/skyfielders/python-skyfield/raw/master/skyfield/data/constellations.zip"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    CONSTELLATION_ZIP_PATH.write_bytes(r.content)


def _load_constellation_boundaries():
    global _constellation_boundaries_cache
    if _constellation_boundaries_cache is not None:
        return _constellation_boundaries_cache

    try:
        _download_constellations()
    except Exception:
        _constellation_boundaries_cache = {}
        return {}

    import zipfile
    boundaries = {}
    try:
        with zipfile.ZipFile(CONSTELLATION_ZIP_PATH) as zf:
            raw = zf.read("bound_20.dat").decode("ascii")
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(";")
            if len(parts) != 3:
                continue
            try:
                ra = float(parts[0])
                dec = float(parts[1])
                abbr = parts[2].strip()
                boundaries.setdefault(abbr, []).append((ra, dec))
            except ValueError:
                continue
    except Exception:
        pass
    _constellation_boundaries_cache = boundaries
    return boundaries


def _point_in_polygon(ra, dec, vertices):
    inside = False
    n = len(vertices)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        if (vertices[i][1] > dec) != (vertices[j][1] > dec):
            xj, yj = vertices[j]
            xi, yi = vertices[i]
            x_intersect = xj + (dec - yj) * (xi - xj) / max((yi - yj), 1e-9)
            if ra < x_intersect:
                inside = not inside
        j = i
    return inside


def _constellation_at(ra_hours, dec_deg):
    boundaries = _load_constellation_boundaries()
    if not boundaries:
        return None
    bw_ra = ra_hours + 0.038
    bw_dec = dec_deg + 0.25
    if bw_ra >= 24.0:
        bw_ra -= 24.0
    for abbr, verts in boundaries.items():
        w = abs(verts[-1][0] - verts[0][0])
        adj_ra = bw_ra
        if w > 12.0:
            if adj_ra < 12.0:
                adj_ra += 24.0
        if _point_in_polygon(adj_ra, bw_dec, verts):
            return abbr
    return None


def get_planet_positions():
    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    t = ts.now()
    results = []
    for name, key in _PLANET_KEY_MAP.items():
        try:
            body = eph[key]
            astrometric = (eph['earth'] + topos).at(t).observe(body).apparent()
            ra, dec, _ = astrometric.radec()
            alt, az, _ = astrometric.altaz()
            el = float(alt.degrees)
            mag = None
            if key == "sun":
                mag = -26.74
            elif key == "moon":
                mag = -12.74
            results.append({
                "name": name,
                "ra_hours": round(float(ra.hours), 4),
                "dec_deg": round(float(dec.degrees), 4),
                "az": round(float(az.degrees), 1),
                "el": round(el, 1),
                "up": el > 0,
                "mag": mag,
                "constellation": _constellation_at(float(ra.hours), float(dec.degrees)),
            })
        except Exception:
            continue
    return results


def list_bright_stars(above_horizon_only=True):
    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    t = ts.now()
    stars = _load_bright_stars()
    results = []
    for s in stars:
        star_obj = Star(ra_hours=s["ra_hours"], dec_degrees=s["dec_deg"])
        astrometric = (eph['earth'] + topos).at(t).observe(star_obj).apparent()
        alt, az, _ = astrometric.altaz()
        el = float(alt.degrees)
        az_val = float(az.degrees)
        if above_horizon_only and el <= 0:
            continue
        results.append({
            "name": s["name"],
            "bayer": s["bayer"],
            "ra_hours": s["ra_hours"],
            "dec_deg": s["dec_deg"],
            "az": round(az_val, 1),
            "el": round(el, 1),
            "mag": s["mag"],
            "constellation": s["constellation"],
        })
    results.sort(key=lambda x: x["mag"])
    return results


def identify_celestial(az, el):
    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    t = ts.now()

    planets = get_planet_positions()
    for p in planets:
        if not p["up"]:
            continue
        d_az = min(abs(p["az"] - az), 360 - abs(p["az"] - az))
        d_el = abs(p["el"] - el)
        if (d_az ** 2 + d_el ** 2) ** 0.5 < 5.0:
            return {
                "type": "planet",
                "name": p["name"],
                "az": p["az"],
                "el": p["el"],
                "mag": p["mag"],
                "constellation": p.get("constellation"),
                "error_deg": round((d_az ** 2 + d_el ** 2) ** 0.5, 1),
            }

    stars = list_bright_stars(above_horizon_only=True)
    for s in stars:
        d_az = min(abs(s["az"] - az), 360 - abs(s["az"] - az))
        d_el = abs(s["el"] - el)
        if (d_az ** 2 + d_el ** 2) ** 0.5 < 5.0:
            return {
                "type": "star",
                "name": s["name"],
                "bayer": s["bayer"],
                "az": s["az"],
                "el": s["el"],
                "mag": s["mag"],
                "constellation": s["constellation"],
                "error_deg": round((d_az ** 2 + d_el ** 2) ** 0.5, 1),
            }

    for p in planets:
        if not p["up"]:
            continue
        d_az = min(abs(p["az"] - az), 360 - abs(p["az"] - az))
        d_el = abs(p["el"] - el)
        if (d_az ** 2 + d_el ** 2) ** 0.5 < 15.0:
            return {
                "type": "planet",
                "name": p["name"],
                "az": p["az"],
                "el": p["el"],
                "mag": p["mag"],
                "constellation": p.get("constellation"),
                "error_deg": round((d_az ** 2 + d_el ** 2) ** 0.5, 1),
            }

    ra_rad = math.radians(az - 180 if az >= 180 else az + 180)
    dec_rad = math.radians(90 - el)
    sin_dec = math.sin(dec_rad)
    cos_dec = math.cos(dec_rad)
    lst_deg = (t.gmst + topos.longitude.degrees)
    ha_deg = lst_deg - az
    sin_ra = math.sin(math.radians(az))
    ra_deg = lst_deg - az
    if ra_deg < 0:
        ra_deg += 360
    ra_hours = ra_deg / 15.0
    dec_deg = el - 90

    alt = math.radians(el)
    az_rad = math.radians(az)
    lat_rad = math.radians(grid_to_latlon(STATION_GRID)[0])
    sin_dec = math.sin(lat_rad) * math.sin(alt) + math.cos(lat_rad) * math.cos(alt) * math.cos(az_rad)
    dec_rad = math.asin(max(-1, min(1, sin_dec)))
    dec_deg = math.degrees(dec_rad)

    cos_ha = (math.sin(alt) - math.sin(lat_rad) * sin_dec) / max((math.cos(lat_rad) * math.cos(dec_rad)), 1e-9)
    cos_ha = max(-1, min(1, cos_ha))
    ha_rad = math.acos(cos_ha)
    ha_deg = math.degrees(ha_rad)
    if math.sin(az_rad) > 0:
        ha_deg = 360 - ha_deg
    lst = (t.ut1.hour * 15 + t.ut1.minute * 0.25 + topos.longitude.degrees) % 360
    ra_deg = (lst - ha_deg) % 360
    ra_hours = ra_deg / 15.0

    constellation = _constellation_at(ra_hours, dec_deg)
    if constellation:
        return {
            "type": "constellation",
            "name": _CONSTELLATION_NAME.get(constellation, constellation),
            "abbreviation": constellation,
            "ra_hours": round(ra_hours, 4),
            "dec_deg": round(dec_deg, 4),
            "error_deg": None,
        }

    return {
        "type": "unknown",
        "ra_hours": round(ra_hours, 4),
        "dec_deg": round(dec_deg, 4),
    }


def celestial_targets():
    results = []
    planets = get_planet_positions()
    for p in planets:
        if p["up"] and p["name"] not in ("Sun",):
            results.append({
                "type": "planet",
                "name": p["name"],
                "az": p["az"],
                "el": p["el"],
                "mag": p["mag"],
                "constellation": p.get("constellation"),
            })
    stars = list_bright_stars(above_horizon_only=True)
    for s in stars[:40]:
        results.append({
            "type": "star",
            "name": s["name"],
            "bayer": s["bayer"],
            "az": s["az"],
            "el": s["el"],
            "mag": s["mag"],
        })
    results.sort(key=lambda x: x["mag"] if x["mag"] is not None else 99)
    return results


def planet_passes(planet_name, days_ahead=7, min_el=0.0):
    key = _PLANET_KEY_MAP.get(planet_name)
    if not key:
        return {"error": f"Unknown planet: {planet_name}"}

    eph = _ephemeris()
    ts = _timescale()
    topos = _observer()
    body = eph[key]
    t0 = ts.now()
    t1 = ts.tt_jd(t0.tt + days_ahead)
    f = almanac.risings_and_settings(eph, body, topos, horizon_degrees=min_el)
    times, events = almanac.find_discrete(t0, t1, f)
    windows = []
    start = t0.utc_iso() if f(t0) else None
    for t, e in zip(times, events):
        if e:
            start = t.utc_iso()
        elif start:
            windows.append({"start": start, "end": t.utc_iso()})
            start = None
    if start:
        windows.append({"start": start, "end": t1.utc_iso(), "ongoing": True})
    return {
        "planet": planet_name,
        "windows": windows,
        "now": get_planet_positions(),
    }


def astronomy_skyscan_status():
    status = tle_status()
    station = station_position()
    targets = celestial_targets()
    active_target = targets[0] if targets else None
    return {
        "mode": "celestial",
        "station": station,
        "tle_stale": status["stale"],
        "tle_fetched_at": status["fetched_at"],
        "active_target": active_target,
        "celestial_targets": targets[:15],
        "moon": moon_now(),
    }


def astronomy_polar_plot_svg(size=300):
    planets = get_planet_positions()
    stars = list_bright_stars(above_horizon_only=True)

    cx = size / 2
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'width="{size}" height="{size}">',
        f'<rect width="{size}" height="{size}" fill="#0b0e14"/>',
    ]

    for el in [30, 60]:
        r = (90 - el) / 90 * (size / 2 - 20)
        lines.append(
            f'<circle cx="{cx}" cy="{cx}" r="{r:.1f}" fill="none" '
            f'stroke="#1a2030" stroke-width="0.5" stroke-dasharray="4,4"/>'
        )

    for az, label in [(0, "N"), (90, "E"), (180, "S"), (270, "W")]:
        x, y = _azel_to_svg(az, 5, size)
        lines.append(
            f'<text x="{x:.0f}" y="{y:.0f}" fill="#4a5568" font-size="9" '
            f'font-family="monospace" text-anchor="middle" dominant-baseline="middle">{label}</text>'
        )

    lines.append(f'<circle cx="{cx}" cy="{cx}" r="2" fill="#2d3748"/>')

    for s in stars[:60]:
        if s["el"] <= 0:
            continue
        x, y = _azel_to_svg(s["az"], s["el"], size)
        r_dot = max(1.0, 3.0 - s["mag"] * 0.5)
        opacity = max(0.15, min(1.0, 1.0 - s["mag"] / 6.0))
        lines.append(
            f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r_dot:.1f}" fill="#f0e7d2" '
            f'opacity="{opacity:.2f}">'
            f'<title>{s["name"]} ({s["bayer"]}) mag {s["mag"]}</title></circle>'
        )

    for p in planets:
        if not p["up"]:
            continue
        x, y = _azel_to_svg(p["az"], p["el"], size)
        color = "#f6e05e" if p["name"] in ("Sun", "Moon") else "#f6ad55"
        r_planet = 4
        lines.append(
            f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r_planet}" fill="{color}" '
            f'stroke="#2d3748" stroke-width="1">'
            f'<title>{p["name"]} az={p["az"]} el={p["el"]}</title></circle>'
        )
        lines.append(
            f'<text x="{x + 6:.0f}" y="{y - 3:.0f}" fill="#e2e8f0" font-size="8" '
            f'font-family="monospace">{p["name"]}</text>'
        )

    label_planets = [p["name"] for p in planets if p["up"]]
    star_count = len([s for s in stars if s["el"] > 0])
    lines.append(
        f'<text x="8" y="{size - 6:.0f}" fill="#718096" font-size="8" '
        f'font-family="monospace">{star_count} stars • {" ".join(label_planets[:4])}</text>'
    )

    lines.append("</svg>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 5.6  SDR / satdump capture scheduler
# ---------------------------------------------------------------------------

CRON_DIR = SCRIPT_DIR / "data" / "satdump_jobs"
CRON_DIR.mkdir(parents=True, exist_ok=True)

SATELLITE_SDR_CONFIG = {
    "NOAA 18": {"freq": 137.9125e6, "mode": "APT", "sample_rate": 2.4e6},
    "NOAA 19": {"freq": 137.1000e6, "mode": "APT", "sample_rate": 2.4e6},
    "NOAA 15": {"freq": 137.6200e6, "mode": "APT", "sample_rate": 2.4e6},
}

SATDUMP_OUTPUT_DIR = Path("/var/www/gobox/public/gallery")


def schedule_satdump(pass_id):
    p = get_pass_with_doppler(pass_id)
    if not p:
        return {"error": "Pass not found"}
    sat_name = p["satellite_name"]
    cfg = SATELLITE_SDR_CONFIG.get(sat_name)
    if not cfg:
        return {"error": f"No SDR config for {sat_name}"}
    job_path = CRON_DIR / f"pass_{pass_id}.json"
    job = {
        "pass_id": pass_id,
        "satellite": sat_name,
        "aos": p["aos"],
        "los": p["los"],
        "max_el": p["max_el"],
        "freq_hz": cfg["freq"],
        "mode": cfg["mode"],
        "sample_rate": cfg["sample_rate"],
        "output_dir": str(SATDUMP_OUTPUT_DIR),
        "scheduled_at": _now(),
        "completed": False,
    }
    job_path.write_text(json.dumps(job, indent=2))
    return {"ok": True, "job": job}


def list_scheduled_captures():
    jobs = []
    for path in sorted(CRON_DIR.glob("pass_*.json")):
        try:
            j = json.loads(path.read_text())
            j["job_id"] = path.stem
            jobs.append(j)
        except Exception:
            continue
    jobs.sort(key=lambda x: x.get("aos", ""))
    return jobs


def cancel_capture(job_id):
    path = CRON_DIR / f"{job_id}.json"
    if path.exists():
        path.unlink()
        return True
    return False


def run_due_captures():
    now_ts = _now()
    captures = []
    for path in sorted(CRON_DIR.glob("pass_*.json")):
        try:
            j = json.loads(path.read_text())
        except Exception:
            continue
        if j.get("completed"):
            continue
        try:
            aos_dt = datetime.fromisoformat(j["aos"])
        except Exception:
            continue
        now_dt = datetime.fromisoformat(now_ts)
        margin = timedelta(seconds=60)
        if aos_dt - margin <= now_dt <= datetime.fromisoformat(j["los"]):
            captures.append(j)
            j["completed"] = True
            path.write_text(json.dumps(j, indent=2))
    return captures


# ---------------------------------------------------------------------------
# Init — seed DB on import
# ---------------------------------------------------------------------------

seed_satellites()

# Try to seed TLEs from cached files if DB is empty
d = db()
count = d.execute("SELECT COUNT(*) FROM ephemeris").fetchone()[0]
if count == 0:
    for fname in TLE_SOURCES:
        path = SPACE_DATA_DIR / fname
        if path.exists():
            pairs = _parse_tles(path.read_text())
            now_ts = _now()
            for norad, l1, l2 in pairs:
                d.execute(
                    "INSERT OR IGNORE INTO ephemeris (norad_id, tle_line1, tle_line2, source_file, fetched_at) "
                    "VALUES (?,?,?,?,?)",
                    (norad, l1, l2, fname, now_ts),
                )
            d.commit()
    # If we seeded from cache, also rebuild passes
    if d.execute("SELECT COUNT(*) FROM ephemeris").fetchone()[0] > 0:
        d.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('tle_fetched_at', ?)", (_now(),))
        d.commit()
        try:
            rebuild_passes()
        except Exception:
            pass
