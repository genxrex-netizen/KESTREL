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
    base = {"lat": None, "lon": None, "addressee": None, "msg_num": None}

    if not info:
        return {**base, "packet_type": "unknown", "comment": ""}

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
        return {**base, "packet_type": "position", "comment": comment.strip(), "lat": lat, "lon": lon}

    if c == ':':
        m = re.match(r'^:([^:]{1,9}):(.*)$', info)
        if m:
            addressee, body = m.group(1).strip(), m.group(2)
            # ack/rej per APRS101 ch.14: "ackNNN" / "rejNNN", NNN alnum per spec
            # though real-world encoders use digits. Kept as distinct packet
            # types (previously both collapsed to "ack") so a thread can report
            # "rejected" honestly instead of a false-positive ack.
            ack_m = re.match(r'^(ack|rej)([A-Za-z0-9]+)$', body)
            if ack_m:
                kind, num = ack_m.group(1), ack_m.group(2)
                return {**base, "packet_type": "ack" if kind == "ack" else "rej",
                        "comment": f"{body} → {addressee}", "addressee": addressee, "msg_num": num}
            msg_m = re.match(r'^(.*)\{([A-Za-z0-9]+)$', body)
            text = msg_m.group(1) if msg_m else body
            num = msg_m.group(2) if msg_m else None
            return {**base, "packet_type": "message", "comment": f"to {addressee}: {text}",
                    "addressee": addressee, "msg_num": num}
        return {**base, "packet_type": "message", "comment": info[1:].strip()}

    if c == '_':
        return {**base, "packet_type": "weather", "comment": info[1:].strip()}

    if c == '>':
        return {**base, "packet_type": "status", "comment": info[1:].strip()}

    if c in "`'":
        return {**base, "packet_type": "mic-e", "comment": ""}

    return {**base, "packet_type": "unknown", "comment": info.strip()}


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
        "addressee": parsed["addressee"],
        "msg_num": parsed["msg_num"],
        "received_at": now(),
    }
    cur = db.execute(
        "INSERT INTO aprs_packets (callsign, direction, packet_type, comment, path, raw_line, raw_parsed, lat, lon, addressee, msg_num, received_at) "
        "VALUES (:callsign,:direction,:packet_type,:comment,:path,:raw_line,:raw_parsed,:lat,:lon,:addressee,:msg_num,:received_at)",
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


def list_threads(hours=24, limit=100):
    """Pair message packets with their correlated ack/rej.

    Per APRS101 ch.14 an ack addresses the message back to its sender with the
    same msg_num, so the key (from, to, msg_num) on a message matches (to, from,
    msg_num) on its ack. msg_num values cycle (1-999, see aprs-ack.py's
    _next_msg_seq) and get reused, so a candidate ack is only valid if it
    arrived after its message — each ack is matched to the earliest still-
    unclaimed message with that key, not just any key match.
    """
    since = (datetime.utcnow() - timedelta(hours=hours)).isoformat()
    messages = db.execute(
        "SELECT * FROM aprs_packets WHERE packet_type='message' AND msg_num IS NOT NULL "
        "AND received_at >= ? ORDER BY id ASC",
        (since,),
    ).fetchall()
    acks = db.execute(
        "SELECT * FROM aprs_packets WHERE packet_type IN ('ack','rej') AND msg_num IS NOT NULL "
        "AND received_at >= ? ORDER BY id ASC",
        (since,),
    ).fetchall()

    acks_by_key = {}
    for a in acks:
        key = (a["callsign"], a["addressee"], a["msg_num"])
        acks_by_key.setdefault(key, []).append(dict(a))

    threads = []
    for m in messages:
        key = (m["addressee"], m["callsign"], m["msg_num"])
        candidates = acks_by_key.get(key, [])
        matched = None
        for i, a in enumerate(candidates):
            if a["id"] > m["id"]:
                matched = candidates.pop(i)
                break
        thread = dict(m)
        thread["ack"] = matched
        thread["status"] = "rejected" if matched and matched["packet_type"] == "rej" else ("acked" if matched else "pending")
        threads.append(thread)

    threads.sort(key=lambda t: t["id"], reverse=True)
    return threads[:limit]
