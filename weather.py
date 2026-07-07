"""Sensor history DB + offline forecast (Phase 4).

No live sensors are wired up yet (Phase 6) — every reading currently comes
from the manual entry form behind the APRS WX beacon (`/wx/send`), which
calls log_reading() below. The schema and rollup logic are written to
already match the eventual live-sensor shape (raw feed -> hourly rollup),
so nothing here needs to change once real hardware starts posting readings.

Retention: raw readings kept 90 days, hourly aggregates kept forever.
"""
from datetime import datetime, timedelta

from models import db, now

RAW_RETENTION_DAYS = 90
PURGE_CHECK_INTERVAL = timedelta(days=1)


def _hour_bucket(dt):
    return dt.replace(minute=0, second=0, microsecond=0)


def _rollup_hour(hour_start_dt):
    hour_start = hour_start_dt.isoformat()
    hour_end = (hour_start_dt + timedelta(hours=1)).isoformat()
    row = db.execute(
        "SELECT COUNT(*) n, AVG(temp_f) t, AVG(humidity) h, AVG(pressure_mb) p, "
        "AVG(wind_speed) w, MAX(gust) g, MAX(rain_1h) r "
        "FROM wx_reading WHERE ts >= ? AND ts < ?",
        (hour_start, hour_end),
    ).fetchone()
    db.execute(
        "INSERT INTO wx_hourly (hour_ts, sample_count, avg_temp_f, avg_humidity, "
        "avg_pressure_mb, avg_wind_speed, max_gust, max_rain_1h) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(hour_ts) DO UPDATE SET sample_count=excluded.sample_count, "
        "avg_temp_f=excluded.avg_temp_f, avg_humidity=excluded.avg_humidity, "
        "avg_pressure_mb=excluded.avg_pressure_mb, avg_wind_speed=excluded.avg_wind_speed, "
        "max_gust=excluded.max_gust, max_rain_1h=excluded.max_rain_1h",
        (hour_start, row["n"], row["t"], row["h"], row["p"], row["w"], row["g"], row["r"]),
    )
    db.commit()


def _maybe_purge():
    meta = db.execute("SELECT value FROM wx_meta WHERE key='last_purge_at'").fetchone()
    last = datetime.fromisoformat(meta["value"]) if meta else None
    if last and datetime.utcnow() - last < PURGE_CHECK_INTERVAL:
        return
    cutoff = (datetime.utcnow() - timedelta(days=RAW_RETENTION_DAYS)).isoformat()
    db.execute("DELETE FROM wx_reading WHERE ts < ?", (cutoff,))
    db.execute(
        "INSERT INTO wx_meta (key, value) VALUES ('last_purge_at', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (now(),),
    )
    db.commit()


def log_reading(wind_dir=None, wind_speed=None, gust=None, temp_f=None,
                 rain_1h=None, rain_24h=None, rain_midnight=None,
                 humidity=None, pressure_mb=None, source='manual', logged_by='private'):
    ts = now()
    db.execute(
        "INSERT INTO wx_reading (ts, temp_f, humidity, pressure_mb, wind_dir, wind_speed, "
        "gust, rain_1h, rain_24h, rain_midnight, source, logged_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, temp_f, humidity, pressure_mb, wind_dir, wind_speed, gust,
         rain_1h, rain_24h, rain_midnight, source, logged_by),
    )
    db.commit()
    _rollup_hour(_hour_bucket(datetime.fromisoformat(ts)))
    _maybe_purge()


def list_readings(limit=20):
    rows = db.execute("SELECT * FROM wx_reading ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def hourly_history(hours=72):
    cutoff = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
    rows = db.execute("SELECT * FROM wx_hourly WHERE hour_ts >= ? ORDER BY hour_ts", (cutoff,)).fetchall()
    return [dict(r) for r in rows]


# ── Pressure tendency (3hr delta classification) ───────────────────────────
# Bands follow the standard maritime/METAR 3-hour barometric tendency
# convention (WMO code 0200-ish, in mb/hPa per 3 hours).

def _classify_trend(delta_3h_mb):
    if delta_3h_mb > 6.0:
        return 'rising rapidly'
    if delta_3h_mb >= 3.1:
        return 'rising'
    if delta_3h_mb >= -3.0:
        return 'steady'
    if delta_3h_mb >= -6.0:
        return 'falling'
    return 'falling rapidly'


def pressure_trend_3h():
    latest = db.execute(
        "SELECT ts, pressure_mb FROM wx_reading WHERE pressure_mb IS NOT NULL ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    if not latest:
        return None
    latest_dt = datetime.fromisoformat(latest["ts"])
    cutoff = (latest_dt - timedelta(hours=3)).isoformat()
    past = db.execute(
        "SELECT ts, pressure_mb FROM wx_reading WHERE pressure_mb IS NOT NULL AND ts <= ? "
        "ORDER BY ts DESC LIMIT 1",
        (cutoff,),
    ).fetchone()
    if not past:
        return {
            'current_mb': round(latest["pressure_mb"], 1), 'delta_3h_mb': None,
            'label': 'not enough history yet', 'as_of': latest["ts"],
        }
    delta = latest["pressure_mb"] - past["pressure_mb"]
    return {
        'current_mb': round(latest["pressure_mb"], 1), 'delta_3h_mb': round(delta, 1),
        'label': _classify_trend(delta), 'as_of': latest["ts"],
    }


# ── Zambretti forecaster ────────────────────────────────────────────────────
# Classic Negretti & Zambra barometer algorithm (1920), digitized per the
# widely-used beteljuice.com constants (as carried forward by pywws and
# other open weather-station projects). GoBox is fixed at Daytona Beach, FL
# (northern hemisphere), so `north` is hardcoded rather than configurable.

_WIND_ADJUST = (5.2, 4.2, 3.2, 1.05, -1.1, -3.15, -5.2, -8.35,
                -11.5, -9.4, -7.3, -5.25, -3.2, -1.15, 0.9, 3.05)  # N..NNW, 16-point compass
_RISING_TABLE  = ('A', 'B', 'B', 'C', 'F', 'G', 'I', 'J', 'L', 'M', 'M', 'Q', 'T', 'Y')
_FALLING_TABLE = ('B', 'D', 'H', 'O', 'R', 'U', 'V', 'X', 'X', 'Z')
_STEADY_TABLE  = ('A', 'B', 'B', 'B', 'E', 'K', 'N', 'N', 'P', 'P', 'S', 'W', 'W', 'X', 'X', 'X', 'Z')

FORECAST_TEXT = {
    'A': "Settled fine", 'B': "Fine weather", 'C': "Becoming fine",
    'D': "Fine, becoming less settled", 'E': "Fine, possible showers",
    'F': "Fairly fine, improving", 'G': "Fairly fine, possible showers early",
    'H': "Fairly fine, showery later", 'I': "Showery early, improving",
    'J': "Changeable, mending", 'K': "Fairly fine, showers likely",
    'L': "Rather unsettled clearing later", 'M': "Unsettled, probably improving",
    'N': "Showery, bright intervals", 'O': "Showery, becoming less settled",
    'P': "Changeable, some rain", 'Q': "Unsettled, short fine intervals",
    'R': "Unsettled, rain later", 'S': "Unsettled, some rain",
    'T': "Mostly very unsettled", 'U': "Occasional rain, worsening",
    'V': "Rain at times, very unsettled", 'W': "Rain at frequent intervals",
    'X': "Rain, very unsettled", 'Y': "Stormy, may improve", 'Z': "Stormy, much rain",
}


def _deg_to_compass16(deg):
    return int((deg % 360) / 22.5 + 0.5) % 16


def zambretti_code(pressure_mb, month, wind_dir_deg=None, trend_mb_per_hr=0.0,
                    north=True, baro_top=1050.0, baro_bottom=950.0):
    """trend_mb_per_hr must be a rate (mb/hour), not a raw multi-hour delta —
    the ±0.1 branch thresholds below are calibrated against that reference
    implementation's units, so a 3-hour delta must be divided by 3 first."""
    p = 950.0 + (100.0 * (pressure_mb - baro_bottom) / (baro_top - baro_bottom))
    if wind_dir_deg is not None:
        idx = _deg_to_compass16(wind_dir_deg)
        if not north:
            idx = (idx + 8) % 16
        p += _WIND_ADJUST[idx]
    summer = 4 <= month <= 9
    if trend_mb_per_hr >= 0.1:
        if north == summer:
            p += 3.2
        f = 0.1740 * (1031.40 - p)
        table = _RISING_TABLE
    elif trend_mb_per_hr <= -0.1:
        if north == summer:
            p -= 3.2
        f = 0.1553 * (1029.95 - p)
        table = _FALLING_TABLE
    else:
        f = 0.2314 * (1030.81 - p)
        table = _STEADY_TABLE
    idx = min(max(int(f + 0.5), 0), len(table) - 1)
    return table[idx]


def forecast():
    trend = pressure_trend_3h()
    if not trend:
        return {'available': False, 'reason': 'No pressure readings logged yet — send a WX beacon with pressure filled in.'}
    if trend['delta_3h_mb'] is None:
        return {'available': False, 'reason': 'Need a reading from ~3 hours ago to compute a trend — check back after logging more.'}
    latest = db.execute(
        "SELECT * FROM wx_reading WHERE pressure_mb IS NOT NULL ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    month = datetime.fromisoformat(latest["ts"]).month
    code = zambretti_code(latest["pressure_mb"], month, latest["wind_dir"], trend['delta_3h_mb'] / 3.0)
    return {
        'available': True,
        'as_of': latest["ts"],
        'pressure_mb': trend['current_mb'],
        'trend': trend['label'],
        'trend_delta_3h_mb': trend['delta_3h_mb'],
        'zambretti_code': code,
        'zambretti_text': FORECAST_TEXT[code],
    }
