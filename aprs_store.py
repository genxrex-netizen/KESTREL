import json
import re
from datetime import datetime, timedelta

from models import db, now

_LAT_RE = re.compile(r'^(\d{4}\.\d{2})([NS])')
_LON_RE = re.compile(r'([0-1]\d{4}\.\d{2})([EW])')


def _dm_to_deg(dm, hemi, lon=False):
    width = 5 if lon else 4
    deg = int(dm[:width - 2])
    minutes = float(dm[width - 2:])
    val = deg + minutes / 60
    return -val if hemi in ('S', 'W') else val


def classify_packet(info):
    """Lightweight APRS info-field classifier — enough for badges/display without
    the aprslib dependency (not apt-installed on this host yet). Handles the
    uncompressed position report / message / weather / status prefixes per
    APRS101; Mic-E and compressed positions fall back to 'unknown' rather than
    guessing at a binary format.
    """
    if not info:
        return {"packet_type": "unknown", "comment": "", "lat": None, "lon": None}

    c = info[0]
    if c in '!=/@':
        rest = info[1:]
        if c in '/@':  # timestamp-prefixed, 7 chars (DDHHMMz or DDHHMM/)
            rest = rest[7:]
        m_lat = _LAT_RE.match(rest)
        lat = lon = None
        comment = rest
        if m_lat:
            after_lat = rest[len(m_lat.group(0)) + 1:]  # +1 skips symbol table char
            m_lon = _LON_RE.match(after_lat)
            if m_lon:
                lat = _dm_to_deg(m_lat.group(1), m_lat.group(2))
                lon = _dm_to_deg(m_lon.group(1), m_lon.group(2), lon=True)
                comment = after_lat[len(m_lon.group(0)) + 1:]
        return {"packet_type": "position", "comment": comment.strip(), "lat": lat, "lon": lon}

    if c == ':':
        m = re.match(r'^:([^:]{1,9}):(.*)$', info)
        if m:
            addressee, body = m.group(1).strip(), m.group(2)
            if re.match(r'^ack\d', body) or re.match(r'^rej\d', body):
                return {"packet_type": "ack", "comment": f"{body} → {addressee}", "lat": None, "lon": None}
            return {"packet_type": "message", "comment": f"to {addressee}: {re.sub(r'\{.*$', '', body)}", "lat": None, "lon": None}
        return {"packet_type": "message", "comment": info[1:].strip(), "lat": None, "lon": None}

    if c == '_':
        return {"packet_type": "weather", "comment": info[1:].strip(), "lat": None, "lon": None}

    if c == '>':
        return {"packet_type": "status", "comment": info[1:].strip(), "lat": None, "lon": None}

    if c in "`'":
        return {"packet_type": "mic-e", "comment": "", "lat": None, "lon": None}

    return {"packet_type": "unknown", "comment": info.strip(), "lat": None, "lon": None}


def log_packet(callsign, direction, path, raw_line, info):
    parsed = classify_packet(info)
    row = {
        "callsign": callsign.upper(),
        "direction": direction,
        "packet_type": parsed["packet_type"],
        "comment": parsed["comment"][:200],
        "path": path or "",
        "raw_line": raw_line,
        "raw_parsed": json.dumps(parsed),
        "lat": parsed["lat"],
        "lon": parsed["lon"],
        "received_at": now(),
    }
    cur = db.execute(
        "INSERT INTO aprs_packets (callsign, direction, packet_type, comment, path, raw_line, raw_parsed, lat, lon, received_at) "
        "VALUES (:callsign,:direction,:packet_type,:comment,:path,:raw_line,:raw_parsed,:lat,:lon,:received_at)",
        row,
    )
    db.commit()
    row["id"] = cur.lastrowid
    return row


def list_recent(limit=100, callsign=None):
    if callsign:
        rows = db.execute(
            "SELECT * FROM aprs_packets WHERE callsign=? ORDER BY id DESC LIMIT ?",
            (callsign.upper(), limit),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM aprs_packets ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def list_stations(hours=24):
    since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
    rows = db.execute(
        """
        SELECT callsign,
               COUNT(*) AS packet_count,
               MIN(received_at) AS first_heard,
               MAX(received_at) AS last_heard
        FROM aprs_packets
        WHERE received_at >= ?
        GROUP BY callsign
        ORDER BY last_heard DESC
        """,
        (since,),
    ).fetchall()
    stations = []
    for r in rows:
        d = dict(r)
        last = db.execute(
            "SELECT packet_type FROM aprs_packets WHERE callsign=? ORDER BY id DESC LIMIT 1",
            (d["callsign"],),
        ).fetchone()
        d["packet_type"] = last["packet_type"] if last else "unknown"
        stations.append(d)
    return stations


def list_positions(hours=24):
    """Latest known lat/lon per station heard in the window — one row per
    callsign, the most recent packet that actually carried a position (a
    station's later message/status packets shouldn't blank out its last
    known fix)."""
    since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
    rows = db.execute(
        """
        SELECT callsign, lat, lon, comment, packet_type, received_at
        FROM aprs_packets
        WHERE received_at >= ? AND lat IS NOT NULL AND lon IS NOT NULL
          AND id IN (
            SELECT MAX(id) FROM aprs_packets
            WHERE received_at >= ? AND lat IS NOT NULL AND lon IS NOT NULL
            GROUP BY callsign
          )
        ORDER BY received_at DESC
        """,
        (since, since),
    ).fetchall()
    return [dict(r) for r in rows]


def station_detail(callsign, hours=24):
    since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
    callsign = callsign.upper()
    agg = db.execute(
        """
        SELECT COUNT(*) AS packet_count_24h, MIN(received_at) AS first_heard, MAX(received_at) AS last_heard
        FROM aprs_packets WHERE callsign=? AND received_at >= ?
        """,
        (callsign, since),
    ).fetchone()
    if not agg or not agg["packet_count_24h"]:
        return None
    recent = db.execute(
        "SELECT * FROM aprs_packets WHERE callsign=? ORDER BY id DESC LIMIT 50",
        (callsign,),
    ).fetchall()
    by_type = {}
    for r in recent:
        by_type[r["packet_type"]] = by_type.get(r["packet_type"], 0) + 1
    return {
        "callsign": callsign,
        "packet_count_24h": agg["packet_count_24h"],
        "first_heard": agg["first_heard"],
        "last_heard": agg["last_heard"],
        "by_type": by_type,
        "recent": [dict(r) for r in recent],
    }
