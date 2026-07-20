import json
import time
from datetime import datetime, timezone

import weather as wx
import emcomm as ec
import fieldday as fd
import spacecomms as sp
import aprs_store as aprs
from models import get_state, set_state

# ── Content providers ───────────────────────────────────────────────────────
# Each returns a short uppercase status string for the Nano's LINE2 (bottom
# row), or None when there's nothing real to show — the rotator skips a
# provider with no data rather than sending a blank/placeholder line.

def _p_forecast():
    f = wx.forecast()
    if not f.get('available'):
        return None
    return f"FCST: {f['zambretti_text'].upper()}"


def _p_lightning():
    readings = wx.list_readings(1)
    if not readings or readings[0].get('lightning_strikes') is None:
        return None
    r = readings[0]
    dist = f" {r['lightning_dist_km']:.0f}KM" if r.get('lightning_dist_km') is not None else ''
    n = r['lightning_strikes']
    return f"LIGHTNING: {n} STRIKE{'S' if n != 1 else ''}{dist}"


def _p_incident():
    inc = ec.get_incident()
    name = (inc.get('incident_name') or '').strip()
    if not name:
        return None
    tac = (inc.get('tactical_callsign') or '').strip()
    return f"INCIDENT: {name.upper()}" + (f" ({tac.upper()})" if tac else '')


def _p_fieldday():
    s = fd.summary()
    if not s['total_qsos']:
        return None
    return f"FIELD DAY: {s['total_qsos']} QSO {s['total_points']} PTS"


def _p_iss():
    passes = sp.next_passes(hours_ahead=48, min_el=10.0)
    iss = next((p for p in passes if 'ISS' in p['satellite'].upper()), None)
    if not iss:
        return None
    aos = datetime.fromisoformat(iss['aos'].replace('Z', '+00:00'))
    mins = max(0, int((aos - datetime.now(timezone.utc)).total_seconds() // 60))
    return f"ISS PASS IN {mins}MIN, MAX EL {iss['max_el']:.0f} DEG"


def _p_moon():
    m = sp.moon_now()
    if not m['up']:
        return None
    return f"MOON UP: AZ {m['az']:.0f} EL {m['el']:.0f}"


def _p_aprs():
    stations = aprs.list_stations(hours=24)
    if not stations:
        return None
    n = len(stations)
    return f"APRS: {n} STATION{'S' if n != 1 else ''} HEARD 24H"


PROVIDERS = {
    'forecast':  {'label': 'Weather forecast (Zambretti)', 'fn': _p_forecast},
    'lightning': {'label': 'Lightning detections',         'fn': _p_lightning},
    'incident':  {'label': 'EMCOMM incident',              'fn': _p_incident},
    'fieldday':  {'label': 'Field Day score',              'fn': _p_fieldday},
    'iss':       {'label': 'Next ISS pass',                'fn': _p_iss},
    'moon':      {'label': 'Moon position',                'fn': _p_moon},
    'aprs':      {'label': 'APRS stations heard (24h)',    'fn': _p_aprs},
}

_DEFAULT_ENABLED = ['forecast', 'lightning', 'incident', 'iss']

# ── Rotation settings (persisted in the generic activity_state key/value
# table — no dedicated meta table needed for three scalar settings) ─────────

def get_settings():
    enabled = json.loads(get_state('led_rotation_enabled', json.dumps(_DEFAULT_ENABLED)))
    interval_s = int(get_state('led_rotation_interval_s', '20'))
    running = get_state('led_rotation_running', '0') == '1'
    brightness = int(get_state('led_brightness', '100'))
    return {'enabled': enabled, 'interval_s': interval_s, 'running': running, 'brightness': brightness}


def set_settings(enabled=None, interval_s=None, running=None, brightness=None):
    if enabled is not None:
        set_state('led_rotation_enabled', json.dumps([k for k in enabled if k in PROVIDERS]))
    if interval_s is not None:
        set_state('led_rotation_interval_s', str(max(5, int(interval_s))))
    if running is not None:
        set_state('led_rotation_running', '1' if running else '0')
    if brightness is not None:
        set_state('led_brightness', str(max(1, min(100, int(brightness)))))
    return get_settings()


# ── Lightning safety alert ───────────────────────────────────────────────
# Fired from arduino_monitor() the instant a WX line carries a genuine
# AS3935 strike (lightning_strikes is a one-shot per-reading flag, not a
# running counter — see weather.py's parse_arduino_line), not on the
# rotation's own poll cycle, so the warning is on-screen within ~2s of a
# real strike rather than waiting up to interval_s.

# v3: firmware's ALERT: command now takes "<top>|<bottom>" and renders both
# lines scrolling (no truncation), rather than v2's single scale-2 line.
LIGHTNING_ALERT_TOP = "LIGHTNING NEAR!"
LIGHTNING_ALERT_BOTTOM = "SEEK SHELTER!!"
LIGHTNING_ALERT_WIRE = f"{LIGHTNING_ALERT_TOP}|{LIGHTNING_ALERT_BOTTOM}"
LIGHTNING_ALERT_TEXT = f"{LIGHTNING_ALERT_TOP} {LIGHTNING_ALERT_BOTTOM}"  # human-readable, for UI/log display only
_ALERT_HOLD_S = 60  # each new strike re-extends this, so an active storm keeps the warning up continuously

_lightning_alert_until = 0.0

def trigger_lightning_alert():
    global _lightning_alert_until
    _lightning_alert_until = time.time() + _ALERT_HOLD_S


def lightning_alert_active():
    return time.time() < _lightning_alert_until


_rotation_index = 0

def render_next():
    """Advance the rotation and return (key, text) for the next enabled
    provider that actually has data, or None if nothing's available.
    Skips providers within the same call rather than sending a blank line
    when e.g. no incident is set — the display should never go dark for a
    disabled/no-data slot when other slots have real content."""
    global _rotation_index
    keys = get_settings()['enabled']
    if not keys:
        return None
    n = len(keys)
    for i in range(n):
        idx = (_rotation_index + i) % n
        key = keys[idx]
        provider = PROVIDERS.get(key)
        if not provider:
            continue
        try:
            text = provider['fn']()
        except Exception:
            text = None
        if text:
            _rotation_index = (idx + 1) % n
            return key, text[:200]
    return None
