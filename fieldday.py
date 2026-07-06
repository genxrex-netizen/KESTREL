from models import db, now

BANDS = ["160M", "80M", "40M", "20M", "17M", "15M", "12M", "10M", "6M", "2M", "1.25M", "70CM"]

MODE_CATEGORY = {}
for _m in ("SSB", "USB", "LSB", "FM", "AM", "PH"):
    MODE_CATEGORY[_m] = "PH"
for _m in ("CW",):
    MODE_CATEGORY[_m] = "CW"
for _m in ("FT8", "FT4", "PSK31", "PSK", "RTTY", "JS8", "MFSK", "OLIVIA", "JT65", "DG", "DIGITAL"):
    MODE_CATEGORY[_m] = "DG"

CATEGORY_POINTS = {"PH": 1, "CW": 2, "DG": 2}

BAND_FREQ_KHZ = {
    "160M": 1800, "80M": 3600, "40M": 7100, "20M": 14100, "17M": 18100,
    "15M": 21100, "12M": 24900, "10M": 28100, "6M": 50100, "2M": 144100,
    "1.25M": 222100, "70CM": 432100,
}


def get_settings():
    row = db.execute("SELECT * FROM fd_settings WHERE id=1").fetchone()
    return dict(row) if row else {}


def set_settings(station_call, station_class, station_section):
    db.execute(
        "UPDATE fd_settings SET station_call=?, station_class=?, station_section=? WHERE id=1",
        (station_call.strip().upper(), station_class.strip().upper(), station_section.strip().upper()),
    )
    db.commit()


def log_qso(callsign, band, mode, their_class, their_section, logged_by):
    callsign = callsign.strip().upper()
    band = band.strip().upper()
    mode = mode.strip().upper()
    their_class = (their_class or "").strip().upper()
    their_section = (their_section or "").strip().upper()
    category = MODE_CATEGORY.get(mode, "PH")

    dupe_row = db.execute(
        "SELECT id FROM fd_qso WHERE callsign=? AND band=? AND mode_category=? AND is_dupe=0",
        (callsign, band, category),
    ).fetchone()
    is_dupe = 1 if dupe_row else 0
    points = 0 if is_dupe else CATEGORY_POINTS.get(category, 1)

    cur = db.execute(
        "INSERT INTO fd_qso (ts, callsign, band, mode, mode_category, their_class, their_section, points, is_dupe, logged_by) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (now(), callsign, band, mode, category, their_class, their_section, points, is_dupe, logged_by),
    )
    db.commit()
    return get_qso(cur.lastrowid)


def get_qso(qso_id):
    row = db.execute("SELECT * FROM fd_qso WHERE id=?", (qso_id,)).fetchone()
    return dict(row) if row else None


def delete_qso(qso_id):
    db.execute("DELETE FROM fd_qso WHERE id=?", (qso_id,))
    db.commit()


def list_qsos():
    rows = db.execute("SELECT * FROM fd_qso ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def summary():
    rows = list_qsos()
    total_points = sum(r["points"] for r in rows)
    total_qsos = len(rows)
    dupes = sum(1 for r in rows if r["is_dupe"])
    by_band_mode = {}
    for r in rows:
        if r["is_dupe"]:
            continue
        key = f'{r["band"]}/{r["mode_category"]}'
        by_band_mode[key] = by_band_mode.get(key, 0) + 1
    return {
        "total_points": total_points,
        "total_qsos": total_qsos,
        "dupes": dupes,
        "by_band_mode": by_band_mode,
        "recent": rows[:15],
    }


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
            f"<BAND:{len(r['band'].lower())}>{r['band'].lower()}",
            f"<MODE:{len(r['mode'])}>{r['mode']}",
        ]
        if r["their_class"]:
            fields.append(f"<CLASS:{len(r['their_class'])}>{r['their_class']}")
        if r["their_section"]:
            fields.append(f"<ARRL_SECT:{len(r['their_section'])}>{r['their_section']}")
        fields.append("<EOR>")
        lines.append("".join(fields))
    return "\n".join(lines) + "\n"


def export_cabrillo():
    s = get_settings()
    lines = [
        "START-OF-LOG: 3.0",
        "CONTEST: ARRL-FIELD-DAY",
        f"CALLSIGN: {s.get('station_call', '')}",
        f"CLASS: {s.get('station_class', '')}",
        f"ARRL-SECTION: {s.get('station_section', '')}",
    ]
    for r in reversed(list_qsos()):
        date_part, time_part = r["ts"].split("T")
        time_hm = time_part[:5].replace(":", "")
        freq = BAND_FREQ_KHZ.get(r["band"], 0)
        lines.append(
            f"QSO: {freq:>5} {r['mode_category']:<2} {date_part} {time_hm} "
            f"{s.get('station_call', ''):<13} {s.get('station_class', ''):<4} {s.get('station_section', ''):<4} "
            f"{r['callsign']:<13} {r['their_class']:<4} {r['their_section']:<4}"
        )
    lines.append("END-OF-LOG:")
    return "\n".join(lines) + "\n"
