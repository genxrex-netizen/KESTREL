"""Phase 4.4 — SMS weather inputs (cellular signaling channel, no data path).

Pull-only for now: GoBox texts a real aviation weather provider (Leidos
1800WXBrief) and parses the reply. This is a wide-area ground-truth cross-check
against the local BME280/APRS-overheard readings, delivered over the surviving
SMS-ONLY path per the Connectivity Doctrine — it works even with no WAN/data.

Per GoBox-Redesign-Master.md §4.4:
- Push (weatherUSA Aware NWS alerts, AlertVolusia) is a later followup, not built here.
- BoltWX pull is NOT implemented — the vault's researched number is flagged as
  hallucinated (it's actually BoltWX's Zoom dial-in). Get the real number from
  boltwx.com before wiring that source up.
- Inbound SMS weather *queries from other people* (someone texting GoBox asking
  for conditions) is a separate later followup, not this module's job — this
  module is GoBox acting as the SMS client, not the SMS weather server.

**METAR reply format — CONFIRMED REAL 2026-07-15**, and it contradicts the vault
doc's assumption. The doc claimed the `PT` flag returns raw METAR groups
(`09012KT`, `28/22`, `A3012`) with the conversational translator disabled. A
real pull against KDAB proved the opposite: `PT` still returns a plain-English
sentence, e.g. "Current conditions at KDAB, issued Jul 15 at 1753Z. Wind from
260° at 9 knots with gusts to 17 knots, 10 statute miles visibility, ...
Temperature 32°C, Dewpoint 22°C, Altimeter is 30.08. Remarks: ... sea level
pressure 1018.5 hectopascals ..." — a real fixture of this exact reply is
saved at data/wx_sms_fixtures/metar_kdab_2026-07-15.txt. parse_metar() below
is written against this real format, not the vault doc's guess.

**TAF reply format is still UNVERIFIED** — no real TAF pull has been tried
against this modem yet. classify_reply()'s TAF detection is a best-effort
guess (looks for a literal "TAF" or "Terminal Aerodrome Forecast" mention);
TAF replies are stored as raw text only, not field-parsed, until a real
sample confirms the format the same way METAR's now is.
"""
import json
import re

import sms
import weather
from models import db, now

LEIDOS_NUMBER = '358782'
DEFAULT_STATION = 'KDAB'

_STATION_RE   = re.compile(r'current conditions at ([A-Z]{4})', re.I)
_ISSUED_RE    = re.compile(r'issued ([A-Za-z]+ \d{1,2}) at (\d{3,4})Z', re.I)
_WIND_RE      = re.compile(r'wind from (\d{1,3})°? at (\d{1,3}) knots(?: with gusts to (\d{1,3}) knots)?', re.I)
_WIND_CALM_RE = re.compile(r'wind (?:is )?calm', re.I)
_TEMP_RE      = re.compile(r'temperature (-?\d{1,3})°?c', re.I)
_DEWPOINT_RE  = re.compile(r'dewpoint (-?\d{1,3})°?c', re.I)
_ALTIM_RE     = re.compile(r'altimeter is (\d{1,2}\.\d{1,2})', re.I)
_SLP_RE       = re.compile(r'sea level pressure (\d{3,4}(?:\.\d+)?) hectopascals', re.I)
_VIS_RE       = re.compile(r'(\d+(?:\.\d+)?) statute miles? visibility', re.I)

_TAF_HINT_RE  = re.compile(r'\bTAF\b|terminal aerodrome forecast', re.I)


def _norm_phone(p):
    return re.sub(r'\D', '', p or '')


def is_from_provider(phone):
    return _norm_phone(phone).endswith(LEIDOS_NUMBER)


def classify_reply(body):
    if _STATION_RE.search(body or ''):
        return 'metar'
    if _TAF_HINT_RE.search(body or ''):
        return 'taf'
    return None


def _c_to_f(c):
    return c * 9 / 5 + 32


def parse_metar(raw_text):
    """Regex-searches the real conversational reply format (see module
    docstring) — not the vault doc's originally-assumed raw METAR groups."""
    t = raw_text or ''
    out = {
        'station': None, 'issued': None,
        'wind_dir_deg': None, 'wind_speed_kt': None, 'gust_kt': None,
        'temp_c': None, 'dewpoint_c': None,
        'altimeter_inhg': None, 'pressure_mb': None, 'visibility_mi': None,
    }
    m = _STATION_RE.search(t)
    if m:
        out['station'] = m.group(1).upper()
    m = _ISSUED_RE.search(t)
    if m:
        out['issued'] = f'{m.group(1)} {m.group(2)}Z'
    m = _WIND_RE.search(t)
    if m:
        out['wind_dir_deg'] = int(m.group(1))
        out['wind_speed_kt'] = int(m.group(2))
        out['gust_kt'] = int(m.group(3)) if m.group(3) else None
    elif _WIND_CALM_RE.search(t):
        out['wind_speed_kt'] = 0
    m = _TEMP_RE.search(t)
    if m:
        out['temp_c'] = int(m.group(1))
    m = _DEWPOINT_RE.search(t)
    if m:
        out['dewpoint_c'] = int(m.group(1))
    m = _ALTIM_RE.search(t)
    if m:
        out['altimeter_inhg'] = float(m.group(1))
    m = _SLP_RE.search(t)
    if m:
        out['pressure_mb'] = float(m.group(1))
    m = _VIS_RE.search(t)
    if m:
        out['visibility_mi'] = float(m.group(1))
    return out


def _log_metar_reading(parsed, ts):
    # Prefer the reply's own "sea level pressure ... hectopascals" figure
    # (already mb, no conversion/rounding error) over deriving mb from the
    # altimeter setting.
    pressure_mb = parsed['pressure_mb']
    if pressure_mb is None and parsed['altimeter_inhg'] is not None:
        pressure_mb = parsed['altimeter_inhg'] * 33.8639
    if parsed['temp_c'] is None and pressure_mb is None and parsed['wind_speed_kt'] is None:
        return  # nothing usable parsed out — don't log an all-None reading
    weather.log_reading(
        wind_dir=parsed['wind_dir_deg'],
        wind_speed=(parsed['wind_speed_kt'] * 1.15078) if parsed['wind_speed_kt'] is not None else None,
        gust=(parsed['gust_kt'] * 1.15078) if parsed['gust_kt'] is not None else None,
        temp_f=_c_to_f(parsed['temp_c']) if parsed['temp_c'] is not None else None,
        pressure_mb=pressure_mb,
        source='metar', source_id=parsed['station'] or DEFAULT_STATION, tier=0,
        logged_by='wx-sms-pull',
    )


def request_metar(station=DEFAULT_STATION):
    return sms.create_outbound(LEIDOS_NUMBER, f'METAR {station} PT', 'wx-sms-pull')


def request_taf(station=DEFAULT_STATION):
    return sms.create_outbound(LEIDOS_NUMBER, f'TAF {station} PT', 'wx-sms-pull')


def handle_inbound(phone, body):
    """Called from /api/sms/inbound for every message, alongside the normal
    sms.create_inbound() logging — a provider reply still shows up in the raw
    SMS thread too, this just additionally extracts structured data from it."""
    if not is_from_provider(phone):
        return None
    kind = classify_reply(body)
    if not kind:
        return None
    parsed = parse_metar(body) if kind == 'metar' else {'raw': body}
    station = parsed.get('station') or DEFAULT_STATION
    ts = now()
    db.execute(
        "INSERT INTO wx_products (ts, kind, station, raw_text, parsed_json) VALUES (?,?,?,?,?)",
        (ts, kind, station, body, json.dumps(parsed)),
    )
    db.commit()
    if kind == 'metar':
        _log_metar_reading(parsed, ts)
    return {'kind': kind, 'station': station, 'ts': ts, 'parsed': parsed}


def list_products(kind=None, limit=20):
    if kind:
        rows = db.execute(
            "SELECT * FROM wx_products WHERE kind=? ORDER BY ts DESC LIMIT ?", (kind, limit)
        ).fetchall()
    else:
        rows = db.execute("SELECT * FROM wx_products ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['parsed'] = json.loads(d.pop('parsed_json') or '{}')
        out.append(d)
    return out


def latest_product(kind):
    rows = list_products(kind, limit=1)
    return rows[0] if rows else None
