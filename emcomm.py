from models import db, now

STATUSES = ("sent", "received", "delivered")


def get_incident():
    row = db.execute("SELECT * FROM emcomm_incident WHERE id=1").fetchone()
    return dict(row) if row else {}


def set_incident(incident_name, op_period, position, tactical_callsign):
    db.execute(
        "UPDATE emcomm_incident SET incident_name=?, op_period=?, position=?, tactical_callsign=? WHERE id=1",
        (incident_name.strip(), op_period.strip(), position.strip(), tactical_callsign.strip().upper()),
    )
    db.commit()


def log_activity(entry, logged_by):
    cur = db.execute(
        "INSERT INTO emcomm_log (ts, entry, logged_by) VALUES (?,?,?)",
        (now(), entry.strip(), logged_by),
    )
    db.commit()
    return get_activity(cur.lastrowid)


def get_activity(entry_id):
    row = db.execute("SELECT * FROM emcomm_log WHERE id=?", (entry_id,)).fetchone()
    return dict(row) if row else None


def list_activity():
    rows = db.execute("SELECT * FROM emcomm_log ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def delete_activity(entry_id):
    db.execute("DELETE FROM emcomm_log WHERE id=?", (entry_id,))
    db.commit()


def create_message(msg_to, msg_from, subject, body, logged_by):
    ts = now()
    cur = db.execute(
        "INSERT INTO emcomm_message (ts, msg_to, msg_from, subject, body, status, status_ts, logged_by) "
        "VALUES (?,?,?,?,?,'sent',?,?)",
        (ts, msg_to.strip(), msg_from.strip(), subject.strip(), body.strip(), ts, logged_by),
    )
    db.commit()
    return get_message(cur.lastrowid)


def get_message(msg_id):
    row = db.execute("SELECT * FROM emcomm_message WHERE id=?", (msg_id,)).fetchone()
    return dict(row) if row else None


def set_message_status(msg_id, status):
    if status not in STATUSES:
        return None
    db.execute(
        "UPDATE emcomm_message SET status=?, status_ts=? WHERE id=?",
        (status, now(), msg_id),
    )
    db.commit()
    return get_message(msg_id)


def list_messages():
    rows = db.execute("SELECT * FROM emcomm_message ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def delete_message(msg_id):
    db.execute("DELETE FROM emcomm_message WHERE id=?", (msg_id,))
    db.commit()


def summary():
    log = list_activity()
    msgs = list_messages()
    by_status = {}
    for m in msgs:
        by_status[m["status"]] = by_status.get(m["status"], 0) + 1
    return {
        "incident": get_incident(),
        "log_count": len(log),
        "message_count": len(msgs),
        "by_status": by_status,
        "recent_log": log[:15],
        "recent_messages": msgs[:15],
    }


def export_ics214():
    inc = get_incident()
    lines = [
        "ICS 214 - ACTIVITY LOG",
        f"Incident Name: {inc.get('incident_name', '')}",
        f"Operational Period: {inc.get('op_period', '')}",
        f"Position: {inc.get('position', '')}",
        f"Tactical Callsign: {inc.get('tactical_callsign', '')}",
        "-" * 40,
    ]
    for r in reversed(list_activity()):
        date_part, time_part = r["ts"].split("T")
        time_hm = time_part[:5]
        lines.append(f"{date_part} {time_hm}  {r['entry']}  ({r['logged_by']})")
    return "\n".join(lines) + "\n"


def export_ics213():
    inc = get_incident()
    lines = []
    for r in reversed(list_messages()):
        date_part, time_part = r["ts"].split("T")
        time_hm = time_part[:5]
        lines += [
            "ICS 213 - GENERAL MESSAGE",
            f"Incident Name: {inc.get('incident_name', '')}",
            f"Date/Time: {date_part} {time_hm}",
            f"To: {r['msg_to']}",
            f"From: {r['msg_from']}",
            f"Subject: {r['subject']}",
            "Message:",
            r["body"],
            f"Status: {r['status'].upper()} (as of {r['status_ts']})",
            f"Logged by: {r['logged_by']}",
            "-" * 40,
        ]
    return "\n".join(lines) + "\n"
