import subprocess
from pathlib import Path

from models import db, now

# 'in' rows come from gobox-sms-notify.sh (gammu-smsd RunOnReceive hook, see
# data/gammu-smsdrc-staged); 'out' rows are queued here via gammu-smsd-inject,
# then confirmed by gobox-sms-sent.sh (RunOnSent hook) via mark_sent() below.
DIRECTIONS = ("in", "out")

OUTBOX_PATH = Path("/var/spool/gammu/outbox")

# MMS notifications arrive over the SMS AT channel as a binary WAP-push PDU
# (8-bit DCS), which gammu-smsd's `files` backend decodes as raw octets into
# the .txt body rather than parsing the WSP/MMS content -- there's no real
# MMS support here (see connectivity doctrine: no data/APN path in SMS-ONLY
# mode), so this is a best-effort heuristic, not a real parse. A body that's
# mostly non-printable bytes is a strong tell for undecoded binary content;
# a normal carrier or human text message will be ~100% printable. Unverified
# against a real MMS on this modem/carrier as of 2026-07-15 -- no live sample
# to test against yet.
MMS_PRINTABLE_RATIO_THRESHOLD = 0.85

MMS_AUTOREPLY_TEXT = (
    "GoBox SMS: picture/video messages can't be delivered here -- this system "
    "has no MMS data path right now (SMS-ONLY mode). Please resend as plain text."
)


def is_likely_mms(body):
    if not body:
        return False
    printable = sum(1 for c in body if c.isprintable() or c in "\r\n\t")
    return (printable / len(body)) < MMS_PRINTABLE_RATIO_THRESHOLD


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
        before = set(OUTBOX_PATH.iterdir()) if OUTBOX_PATH.is_dir() else set()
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
    # gammu-smsd-inject writes the spool file synchronously before it returns, but
    # gammu-smsd itself could in principle already be polling and win the race to
    # rename/move it before we list the directory again -- if so this just stays
    # NULL and mark_sent() falls back to matching by phone instead.
    try:
        after = set(OUTBOX_PATH.iterdir())
        new_files = after - before
        if len(new_files) == 1:
            db.execute(
                "UPDATE sms_message SET spool_file=? WHERE id=?",
                (new_files.pop().name, msg_id),
            )
            db.commit()
    except OSError:
        pass
    return get_message(msg_id), None


def mark_sent(spool_file=None, phone=None):
    row = None
    if spool_file:
        row = db.execute(
            "SELECT * FROM sms_message WHERE direction='out' AND status='queued' AND spool_file=?",
            (spool_file,),
        ).fetchone()
    if row is None and phone:
        row = db.execute(
            "SELECT * FROM sms_message WHERE direction='out' AND status='queued' AND phone=? "
            "ORDER BY id ASC LIMIT 1",
            (phone.strip(),),
        ).fetchone()
    if row is None:
        return None
    ts = now()
    db.execute(
        "UPDATE sms_message SET status='sent', status_ts=? WHERE id=?",
        (ts, row["id"]),
    )
    db.commit()
    return get_message(row["id"])


def get_message(msg_id):
    row = db.execute("SELECT * FROM sms_message WHERE id=?", (msg_id,)).fetchone()
    return dict(row) if row else None


def list_messages():
    rows = db.execute("SELECT * FROM sms_message ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]
