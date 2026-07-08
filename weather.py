"""Sensor history DB + offline forecast (Phase 4).

Readings come from two places right now: the manual entry form behind the
APRS WX beacon (`/wx/send`, source='manual'), and real incoming APRS weather
packets overheard on the air (parse_aprs_wx(), source='aprs') — no live local
sensor is wired up yet (Phase 6).

Retention: raw readings kept 90 days, hourly aggregates kept forever.

`tier` follows the trust-tier scheme from the recovered pre-crash multi-source
design (see GoBox-Redesign-Master.md Phase 4 breakout): 0=official product,
1=own calibrated instrument, 2=third-party OTA sensor, 3=derived/experimental.
Only tier 2 (aprs) is populated so far — manual entries are left tier=None
(they're an operator standing in for a not-yet-built local instrument, not a
real sensor reading, so no tier claim is made either way).
"""
import csv
import re
from datetime import datetime, timedelta
from pathlib import Path

from models import db, now

RAW_RETENTION_DAYS = 90
PURGE_CHECK_INTERVAL = timedelta(days=1)
CLIMATOLOGY_CSV = Path(__file__).parent / "data" / "climatology_daytona.csv"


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
                 humidity=None, pressure_mb=None, lightning_dist_km=None,
                 lightning_strikes=None, source='manual', source_id=None,
                 tier=None, logged_by='private'):
    ts = now()
    db.execute(
        "INSERT INTO wx_reading (ts, temp_f, humidity, pressure_mb, wind_dir, wind_speed, "
        "gust, rain_1h, rain_24h, rain_midnight, lightning_dist_km, lightning_strikes, "
        "source, source_id, tier, logged_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, temp_f, humidity, pressure_mb, wind_dir, wind_speed, gust,
         rain_1h, rain_24h, rain_midnight, lightning_dist_km, lightning_strikes,
         source, source_id, tier, logged_by),
    )
    db.commit()
    _rollup_hour(_hour_bucket(datetime.fromisoformat(ts)))
    _maybe_purge()


# ── Incoming APRS WX packet parsing ─────────────────────────────────────────
# Decodes the positionless weather report format (APRS101 ch.12, `_` data
# type) that aprs_wx_info() in blueprints/private.py emits — the inverse of
# that encoder. Complete-format reports (position + weather, `!`/`=` data
# type) are deliberately NOT handled: a moving station's course/speed field
# is textually identical to wind dir/speed, and telling them apart requires
# parsing the position block's symbol code (only `_` means weather). Until
# that's built, guessing would risk storing another station's course/speed
# as if it were wind data.

_WX_POSITIONLESS_RE = re.compile(
    r'^_\d{6}'                             # DDHHMM timestamp
    r'(\d{3}|\.\.\.)/(\d{3}|\.\.\.)'       # wind dir / speed
    r'(?:g(\d{3}))?'                       # gust
    r'(?:t(-\d{2}|\d{3}))?'                # temp F
    r'(?:r(\d{3}))?'                       # rain 1h (hundredths in)
    r'(?:p(\d{3}))?'                       # rain 24h (hundredths in)
    r'(?:P(\d{3}))?'                       # rain since midnight (hundredths in)
    r'(?:h(\d{2}))?'                       # humidity (00 == 100% per spec)
    r'(?:b(\d{5}))?'                       # pressure, tenths of mb
)


def _undot(s):
    return None if s in (None, '...') else int(s)


def parse_aprs_wx(info):
    m = _WX_POSITIONLESS_RE.match(info)
    if not m:
        return None
    wdir, wspd, gust, temp, r1, r24, rmid, hum, pres = m.groups()
    return {
        'wind_dir': _undot(wdir),
        'wind_speed': _undot(wspd),
        'gust': _undot(gust),
        'temp_f': _undot(temp),
        'rain_1h': (int(r1) / 100.0) if r1 else None,
        'rain_24h': (int(r24) / 100.0) if r24 else None,
        'rain_midnight': (int(rmid) / 100.0) if rmid else None,
        'humidity': (100 if hum == '00' else int(hum)) if hum else None,
        'pressure_mb': (int(pres) / 10.0) if pres else None,
    }


# ── Arduino Nano serial ingest ──────────────────────────────────────────────
# Line protocol emitted by the Nano sketch (see arduino/wx_nano/wx_nano.ino):
# "WX,key=val,key=val,...\n" — a simple comma-separated key=value line, one
# per reading interval. Any field whose sensor isn't present/detected on the
# I2C bus is omitted entirely (not zero-filled), same "omit rather than
# dot/zero-fill" convention as aprs_wx_info()/parse_aprs_wx() above — matters
# right now since the wind vane isn't wired yet and the BME280/AS3935 aren't
# either as of this writing (Nano is connected, sensors still in transit).

_ARDUINO_FIELDS = {
    'temp_f', 'humidity', 'pressure_mb', 'wind_dir', 'wind_speed', 'gust',
    'lightning_dist_km', 'lightning_strikes',
}


def parse_arduino_line(line):
    line = line.strip()
    if not line.startswith('WX,'):
        return None
    fields = {}
    for part in line[3:].split(','):
        if '=' not in part:
            continue
        key, val = part.split('=', 1)
        key, val = key.strip(), val.strip()
        if key not in _ARDUINO_FIELDS or val == '':
            continue
        try:
            fields[key] = int(val) if key == 'lightning_strikes' else float(val)
        except ValueError:
            continue
    return fields or None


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
#
# Both this and forecast() below restrict themselves to "our own station"
# readings (tier NULL/manual or tier<=1) and deliberately exclude tier>=2
# (third-party aprs stations overheard on the air). A neighbor's barometer
# reading is real data worth keeping in wx_reading for area-context display,
# but averaging a random station's (possibly differently-calibrated, possibly
# different-altitude) pressure into *our* forecast would silently corrupt it —
# same "official/local beats sensor-inference-from-elsewhere" trust principle
# the recovered pre-crash design calls for.

_LOCAL_TIER_FILTER = "(tier IS NULL OR tier <= 1)"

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
        f"SELECT ts, pressure_mb FROM wx_reading WHERE pressure_mb IS NOT NULL AND {_LOCAL_TIER_FILTER} "
        "ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    if not latest:
        return None
    latest_dt = datetime.fromisoformat(latest["ts"])
    cutoff = (latest_dt - timedelta(hours=3)).isoformat()
    past = db.execute(
        f"SELECT ts, pressure_mb FROM wx_reading WHERE pressure_mb IS NOT NULL AND {_LOCAL_TIER_FILTER} "
        "AND ts <= ? ORDER BY ts DESC LIMIT 1",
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


# ── Climatology (NOAA 1991-2020 daily normals) ─────────────────────────────
# Static seed data, not a live fetch — GoBox is meant to work fully offline in
# the field, so the "normal for this date" reference has to already be on
# disk. Source: NCEI normals-daily 1991-2020, station USW00012834 (Daytona
# Beach Intl AP, FL — the same station whose grid is closest to GoBox's own
# fixed station location). 366 rows (includes Feb 29), one-time load into
# wx_climatology since it never changes at runtime.

def seed_climatology():
    if db.execute("SELECT COUNT(*) n FROM wx_climatology").fetchone()["n"] > 0:
        return
    with open(CLIMATOLOGY_CSV, newline='') as f:
        rows = [
            (int(r["month"]), int(r["day"]), float(r["tavg_f"]), float(r["tmax_f"]), float(r["tmin_f"]))
            for r in csv.DictReader(f)
        ]
    db.executemany(
        "INSERT OR IGNORE INTO wx_climatology (month, day, tavg_normal_f, tmax_normal_f, tmin_normal_f) "
        "VALUES (?,?,?,?,?)",
        rows,
    )
    db.commit()


def climatology_for(month, day):
    row = db.execute(
        "SELECT tavg_normal_f, tmin_normal_f, tmax_normal_f FROM wx_climatology WHERE month=? AND day=?",
        (month, day),
    ).fetchone()
    return dict(row) if row else None


# ── LLM narrative ───────────────────────────────────────────────────────────
# Fuses the latest reading + Zambretti forecast + climatological normal into
# a prompt for the same hailo-ollama model the Librarian uses (private.py's
# /wx/narrative route does the actual HTTP call, mirroring the /llm route's
# pattern — this module only assembles the prompt, same split as
# librarian.build_context()). Zambretti/pressure-tendency stay the no-LLM
# fallback floor per the recovered pre-crash design — this narrative is a
# nice-to-have gloss on top, never a dependency for the numeric forecast.

def narrative_prompt():
    fc = forecast()
    latest = db.execute(
        f"SELECT * FROM wx_reading WHERE {_LOCAL_TIER_FILTER} ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    if not latest:
        return None
    today = datetime.fromisoformat(latest["ts"])
    clim = climatology_for(today.month, today.day)

    lines = [f"Current reading as of {latest['ts'][:16].replace('T', ' ')} UTC:"]
    if latest["temp_f"] is not None:
        lines.append(f"- Temperature: {latest['temp_f']}°F")
    if latest["humidity"] is not None:
        lines.append(f"- Humidity: {latest['humidity']}%")
    if latest["pressure_mb"] is not None:
        lines.append(f"- Pressure: {latest['pressure_mb']} mb")
    if latest["wind_speed"] is not None:
        lines.append(f"- Wind: {latest['wind_speed']} mph @ {latest['wind_dir']}°" if latest["wind_dir"] is not None else f"- Wind speed: {latest['wind_speed']} mph")

    if fc.get("available"):
        lines.append(f"\nZambretti forecast: {fc['zambretti_text']} (pressure {fc['trend']}, {fc['trend_delta_3h_mb']:+} mb/3h)")
    else:
        lines.append(f"\nZambretti forecast: not available ({fc['reason']})")

    if clim:
        lines.append(
            f"\nHistorical normal for {today.strftime('%B %-d')} at this station (1991-2020 NOAA climate normals): "
            f"high {clim['tmax_normal_f']}°F, low {clim['tmin_normal_f']}°F, average {clim['tavg_normal_f']}°F."
        )

    lines.append(
        "\nWrite a short (2-3 sentence) plain-language weather narrative for a field radio operator. "
        "Mention how today compares to the historical normal if given, and what the pressure trend suggests. "
        "Don't invent data not given above."
    )
    return "\n".join(lines)


def forecast():
    trend = pressure_trend_3h()
    if not trend:
        return {'available': False, 'reason': 'No pressure readings logged yet — send a WX beacon with pressure filled in.'}
    if trend['delta_3h_mb'] is None:
        return {'available': False, 'reason': 'Need a reading from ~3 hours ago to compute a trend — check back after logging more.'}
    latest = db.execute(
        f"SELECT * FROM wx_reading WHERE pressure_mb IS NOT NULL AND {_LOCAL_TIER_FILTER} "
        "ORDER BY ts DESC LIMIT 1"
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
