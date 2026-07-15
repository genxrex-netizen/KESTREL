import subprocess

from models import db, now

# 'in' rows come from gobox-sms-notify.sh (gammu-smsd RunOnReceive hook, see
# data/gammu-smsdrc-staged); 'out' rows are queued here via gammu-smsd-inject.
# No RunOnSent hook is wired up yet, so outbound status only ever reaches
# 'queued' or 'error' — never a confirmed 'sent'.
DIRECTIONS = ("in", "out")


def create_inbound(phone, body):
    ts = now()
    cur = db.execute(
        "INSERT INTO sms_message (ts, direction, phone, body, status, status_ts) "
        "VALUES (?, 'in', ?, ?, 'received', ?)",
        (ts, phone.strip(), body, ts),
    )
    db.commit()
    return get_message(cur.lastrowid)


def create_outbound(phone, body, logged_by):
    ts = now()
    cur = db.execute(
        "INSERT INTO sms_message (ts, direction, phone, body, status, status_ts, logged_by) "
        "VALUES (?, 'out', ?, ?, 'queued', ?, ?)",
        (ts, phone.strip(), body, ts, logged_by),
    )
    db.commit()
    msg_id = cur.lastrowid
    try:
        subprocess.run(
            ["gammu-smsd-inject", "TEXT", phone.strip(), "-text", body],
            check=True, capture_output=True, timeout=10,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as e:
        db.execute(
            "UPDATE sms_message SET status='error', status_ts=? WHERE id=?",
            (now(), msg_id),
        )
        db.commit()
        return get_message(msg_id), str(e)
    return get_message(msg_id), None


def get_message(msg_id):
    row = db.execute("SELECT * FROM sms_message WHERE id=?", (msg_id,)).fetchone()
    return dict(row) if row else None


def list_messages():
    rows = db.execute("SELECT * FROM sms_message ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]
