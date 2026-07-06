from flask import Blueprint, request, redirect, url_for, abort, render_template, session, jsonify

import fieldday as fd
from models import db, now
from extensions import app_state, socketio

trusted_bp = Blueprint('trusted', __name__)


@trusted_bp.before_request
def check_emcon():
    if not app_state["byod_enabled"]:
        abort(503)


@trusted_bp.route('/login', methods=['POST'])
def trusted_login():
    code = request.form.get('code', '')
    row = db.execute(
        "SELECT * FROM trusted_codes WHERE code=? AND revoked=0 AND expires_at>?",
        (code, now())
    ).fetchone()
    if row:
        session['trusted_code_valid'] = True
        return redirect(url_for('trusted.home'))
    abort(403)


@trusted_bp.route('/')
def home():
    return render_template('trusted/index.html')


# ── Field Day GOTA logging (Phase 2a) ───────────────────────────────────────

@trusted_bp.route('/fd')
def fd_gota():
    return render_template('trusted/fieldday.html')

@trusted_bp.route('/fd/qso', methods=['POST'])
def fd_gota_log():
    d = request.get_json(silent=True) or request.form
    callsign = (d.get('callsign') or '').strip()
    band = (d.get('band') or '').strip()
    mode = (d.get('mode') or '').strip()
    if not callsign or not band or not mode:
        return jsonify(error='Missing callsign, band, or mode'), 400
    row = fd.log_qso(callsign, band, mode, d.get('their_class', ''), d.get('their_section', ''), 'gota')
    socketio.emit('fd_qso', row)
    return jsonify(row)

@trusted_bp.route('/fd/summary')
def fd_gota_summary():
    return jsonify(fd.summary())
