from datetime import datetime, timedelta

import requests
from skyfield.api import load, wgs84
from skyfield import almanac

from models import db, now
from config import STATION_GRID, STATION_ELEV_M, SPACE_DATA_DIR

SPACE_DATA_DIR.mkdir(exist_ok=True)

TLE_FILES = {
    "stations.txt": "https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
    "amateur.txt":  "https://celestrak.org/NORAD/elements/gp.php?GROUP=amateur&FORMAT=tle",
}

# Curated FM/crossband voice birds — verify current operational status/frequencies
# against the AMSAT status page before operating, satellites go silent/get retired.
SATELLITES = {
    "ISS":   {"tle_name": "ISS (ZARYA)",         "notes": "Crossband repeater 145.990 up (67.0Hz)/437.800 down when active; APRS digi 145.825 FM; occasional SSTV 145.800 FM"},
    "SO-50": {"tle_name": "SAUDISAT 1C (SO-50)", "notes": "Uplink 145.850 FM (67.0Hz tone arms 10min), downlink 436.795 FM"},
    "AO-85": {"tle_name": "FOX-1A (AO-85)",      "notes": "Uplink 435.180 FM (67.0Hz), downlink 145.980 FM"},
    "AO-91": {"tle_name": "RADFXSAT (FOX-1B)",   "notes": "Uplink 435.250 FM (67.0Hz), downlink 145.960 FM"},
    "AO-95": {"tle_name": "FOX-1CLIFF (AO-95)",  "notes": "Uplink 435.250 FM (67.0Hz), downlink 145.880 FM"},
}
TLE_STALE_DAYS = 7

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


def grid_to_latlon(grid):
    grid = grid.strip()
    a = ord('A')
    lon = (ord(grid[0].upper()) - a) * 20 - 180
    lat = (ord(grid[1].upper()) - a) * 10 - 90
    lon += int(grid[2]) * 2
    lat += int(grid[3]) * 1
    if len(grid) >= 6:
        lon += (ord(grid[4].lower()) - ord('a')) * (2 / 24) + (2 / 24) / 2
        lat += (ord(grid[5].lower()) - ord('a')) * (1 / 24) + (1 / 24) / 2
    else:
        lon += 1
        lat += 0.5
    return lat, lon


STATION_LAT, STATION_LON = grid_to_latlon(STATION_GRID)


def observer():
    return wgs84.latlon(STATION_LAT, STATION_LON, elevation_m=STATION_ELEV_M)


def _load_satellites():
    sats = {}
    for fname in TLE_FILES:
        path = SPACE_DATA_DIR / fname
        if path.exists():
            for sat in load.tle_file(str(path)):
                sats[sat.name] = sat
    return sats


def fetch_tles():
    fetched_any = False
    for fname, url in TLE_FILES.items():
        tmp_path = SPACE_DATA_DIR / (fname + ".tmp")
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            if not r.text.startswith("1 ") and "\n1 " not in r.text:
                continue
            tmp_path.write_text(r.text)
            tmp_path.replace(SPACE_DATA_DIR / fname)
            fetched_any = True
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
    if fetched_any:
        db.execute(
            "INSERT INTO sc_meta (key, value) VALUES ('tle_fetched_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (now(),),
        )
        db.commit()
    return fetched_any


def tle_status():
    row = db.execute("SELECT value FROM sc_meta WHERE key='tle_fetched_at'").fetchone()
    fetched_at = row["value"] if row else None
    stale = True
    if fetched_at:
        age = datetime.utcnow() - datetime.fromisoformat(fetched_at)
        stale = age > timedelta(days=TLE_STALE_DAYS)
    return {"fetched_at": fetched_at, "stale": stale}


def next_passes(hours_ahead=48, min_el=10.0):
    sats = _load_satellites()
    ts = _timescale()
    topos = observer()
    t0 = ts.now()
    t1 = ts.tt_jd(t0.tt + hours_ahead / 24.0)
    passes = []
    for label, meta in SATELLITES.items():
        sat = sats.get(meta["tle_name"])
        if not sat:
            continue
        diff = sat - topos
        try:
            times, events = sat.find_events(topos, t0, t1, altitude_degrees=min_el)
        except Exception:
            continue
        current = {}
        for t, e in zip(times, events):
            alt, az, _ = diff.at(t).altaz()
            if e == 0:
                current = {"satellite": label, "notes": meta["notes"], "aos": t.utc_iso(), "aos_az": round(float(az.degrees), 1)}
            elif e == 1 and current:
                current["tca"] = t.utc_iso()
                current["max_el"] = round(float(alt.degrees), 1)
            elif e == 2 and current.get("aos"):
                current["los"] = t.utc_iso()
                current["los_az"] = round(float(az.degrees), 1)
                aos_dt = datetime.fromisoformat(current["aos"])
                los_dt = datetime.fromisoformat(current["los"])
                current["duration_min"] = round((los_dt - aos_dt).total_seconds() / 60, 1)
                passes.append(current)
                current = {}
    passes.sort(key=lambda p: p["aos"])
    return passes


def moon_now():
    eph = _ephemeris()
    ts = _timescale()
    topos = observer()
    t = ts.now()
    astrometric = (eph['earth'] + topos).at(t).observe(eph['moon']).apparent()
    alt, az, dist = astrometric.altaz()
    return {"az": round(float(az.degrees), 1), "el": round(float(alt.degrees), 1), "range_km": round(float(dist.km), 0), "up": bool(alt.degrees > 0)}


def moon_windows(days_ahead=3, min_el=10.0):
    eph = _ephemeris()
    ts = _timescale()
    topos = observer()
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


def get_settings():
    row = db.execute("SELECT * FROM sc_settings WHERE id=1").fetchone()
    return dict(row) if row else {}


def set_settings(station_call, station_grid):
    db.execute(
        "UPDATE sc_settings SET station_call=?, station_grid=? WHERE id=1",
        (station_call.strip().upper(), station_grid.strip()),
    )
    db.commit()


def log_qso(satellite, callsign, their_grid, mode, notes, logged_by):
    settings = get_settings()
    my_grid = (settings.get("station_grid") or STATION_GRID).strip()
    cur = db.execute(
        "INSERT INTO sc_qso (ts, satellite, callsign, my_grid, their_grid, mode, notes, logged_by) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (now(), satellite.strip().upper(), callsign.strip().upper(), my_grid, their_grid.strip().upper(), mode.strip().upper(), (notes or "").strip(), logged_by),
    )
    db.commit()
    return get_qso(cur.lastrowid)


def get_qso(qso_id):
    row = db.execute("SELECT * FROM sc_qso WHERE id=?", (qso_id,)).fetchone()
    return dict(row) if row else None


def delete_qso(qso_id):
    db.execute("DELETE FROM sc_qso WHERE id=?", (qso_id,))
    db.commit()


def list_qsos():
    rows = db.execute("SELECT * FROM sc_qso ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def summary():
    rows = list_qsos()
    by_sat = {}
    for r in rows:
        by_sat[r["satellite"]] = by_sat.get(r["satellite"], 0) + 1
    return {"total_qsos": len(rows), "by_satellite": by_sat, "recent": rows[:15], "settings": get_settings()}


def export_adif():
    lines = ["<ADIF_VER:5>3.1.4", "<PROGRAMID:8>MESH-HUB", "<EOH>"]
    for r in reversed(list_qsos()):
        date_part, time_part = r["ts"].split("T")
        qso_date = date_part.replace("-", "")
        time_on = time_part.split(".")[0].replace(":", "")
        fields = [
            f"<QSO_DATE:{len(qso_date)}>{qso_date}",
            f"<TIME_ON:{len(time_on)}>{time_on}",
            f"<CALL:{len(r['callsign'])}>{r['callsign']}",
            "<PROP_MODE:3>SAT",
            f"<SAT_NAME:{len(r['satellite'])}>{r['satellite']}",
        ]
        if r["mode"]:
            fields.append(f"<MODE:{len(r['mode'])}>{r['mode']}")
        if r["my_grid"]:
            fields.append(f"<MY_GRIDSQUARE:{len(r['my_grid'])}>{r['my_grid']}")
        if r["their_grid"]:
            fields.append(f"<GRIDSQUARE:{len(r['their_grid'])}>{r['their_grid']}")
        if r["notes"]:
            fields.append(f"<COMMENT:{len(r['notes'])}>{r['notes']}")
        fields.append("<EOR>")
        lines.append("".join(fields))
    return "\n".join(lines) + "\n"
