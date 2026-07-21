import requests
from flask import Blueprint, request, redirect, url_for, abort, render_template, session, jsonify, send_file, Response

import fieldday as fd
import emcomm as ec
import spacecomms as sp
import librarian as lib
import education as edu
import connectivity
from models import db, now
from extensions import app_state, socketio
from config import LLM_URL, LLM_MODEL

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


# Mirrors common_bp's unprefixed /api/connectivity, which only the private vhost can reach --
# gobox-portal's nginx config only proxies "/" and "/t/" for the WiFi AP (see gobox-portal vhost),
# so a Trusted-tier page needs this route to exist at /t/api/connectivity specifically.
@trusted_bp.route('/api/connectivity')
def api_connectivity():
    return jsonify(connectivity.get_connectivity_status())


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


# ── EMCOMM tactical station logging (Phase 2b) ──────────────────────────────

@trusted_bp.route('/emcomm')
def emcomm_tactical():
    return render_template('trusted/emcomm.html')

@trusted_bp.route('/emcomm/log', methods=['POST'])
def emcomm_tactical_log():
    d = request.get_json(silent=True) or request.form
    entry = (d.get('entry') or '').strip()
    if not entry:
        return jsonify(error='Missing entry'), 400
    row = ec.log_activity(entry, 'tactical')
    socketio.emit('emcomm_log', row)
    return jsonify(row)

@trusted_bp.route('/emcomm/photo', methods=['POST'])
def emcomm_tactical_photo():
    try:
        row = ec.capture_photo_entry('tactical')
    except RuntimeError as e:
        return jsonify(error=str(e)), 500
    socketio.emit('emcomm_log', row)
    return jsonify(row)

@trusted_bp.route('/emcomm/audio', methods=['POST'])
def emcomm_tactical_audio():
    try:
        row = ec.capture_audio_entry('tactical')
    except RuntimeError as e:
        return jsonify(error=str(e)), 500
    socketio.emit('emcomm_log', row)
    return jsonify(row)

@trusted_bp.route('/emcomm/photo/<int:entry_id>')
def emcomm_tactical_photo_file(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('photo_path'):
        abort(404)
    return send_file(ec.PHOTO_DIR / row['photo_path'])

@trusted_bp.route('/emcomm/audio/<int:entry_id>')
def emcomm_tactical_audio_file(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('audio_path'):
        abort(404)
    return send_file(ec.AUDIO_DIR / row['audio_path'])

@trusted_bp.route('/emcomm/message', methods=['POST'])
def emcomm_tactical_message():
    d = request.get_json(silent=True) or request.form
    msg_to = (d.get('msg_to') or '').strip()
    msg_from = (d.get('msg_from') or '').strip()
    subject = (d.get('subject') or '').strip()
    body = (d.get('body') or '').strip()
    if not msg_to or not msg_from or not body:
        return jsonify(error='Missing to, from, or message'), 400
    row = ec.create_message(msg_to, msg_from, subject, body, 'tactical')
    socketio.emit('emcomm_message', row)
    return jsonify(row)

@trusted_bp.route('/emcomm/message/<int:msg_id>/status', methods=['POST'])
def emcomm_tactical_status(msg_id):
    d = request.get_json(silent=True) or request.form
    status = (d.get('status') or '').strip()
    row = ec.set_message_status(msg_id, status)
    if not row:
        return jsonify(error='Invalid status'), 400
    socketio.emit('emcomm_message', row)
    return jsonify(row)

@trusted_bp.route('/emcomm/summary')
def emcomm_tactical_summary():
    return jsonify(ec.summary())


# ── Space Comms satellite QSO logging (Phase 2c) ────────────────────────────

@trusted_bp.route('/space')
def space_home():
    return render_template('trusted/space.html')

@trusted_bp.route('/astronomy')
def astronomy_home():
    return render_template('trusted/astronomy.html')

@trusted_bp.route('/space/qso', methods=['POST'])
def space_tactical_log():
    d = request.get_json(silent=True) or request.form
    satellite = (d.get('satellite') or '').strip()
    callsign = (d.get('callsign') or '').strip()
    mode = (d.get('mode') or '').strip()
    if not satellite or not callsign or not mode:
        return jsonify(error='Missing satellite, callsign, or mode'), 400
    row = sp.log_qso(satellite, callsign, d.get('their_grid', ''), mode, d.get('notes', ''), 'tactical')
    socketio.emit('sc_qso', row)
    return jsonify(row)

@trusted_bp.route('/space/passes')
def space_tactical_passes():
    return jsonify(passes=sp.next_passes(48, 10.0), satellites=sp.SATELLITES)

@trusted_bp.route('/space/moon')
def space_tactical_moon():
    return jsonify(now=sp.moon_now(), windows=sp.moon_windows(3, 10.0))

@trusted_bp.route('/space/summary')
def space_tactical_summary():
    return jsonify(sp.summary())

# ── Phase 5: Space Ops trusted views ──

import space_ops as so

@trusted_bp.route('/space/ops/passes')
def trust_space_ops_passes():
    passes = so.get_passes(hours_ahead=24)
    return jsonify(passes=passes, tle=so.tle_status())

# ── Phase 5.5: Astronomy Engine (trusted) ──

@trusted_bp.route('/space/ops/astronomy/planets')
def trust_space_ops_astronomy_planets():
    return jsonify(planets=so.get_planet_positions())

@trusted_bp.route('/space/ops/astronomy/stars')
def trust_space_ops_astronomy_stars():
    return jsonify(stars=so.list_bright_stars())

@trusted_bp.route('/space/ops/astronomy/identify')
def trust_space_ops_astronomy_identify():
    try:
        az = float(request.args.get('az', 0))
        el = float(request.args.get('el', 0))
    except (TypeError, ValueError):
        return jsonify(error='az and el required'), 400
    return jsonify(so.identify_celestial(az, el))

@trusted_bp.route('/space/ops/astronomy/polar.svg')
def trust_space_ops_astronomy_polar():
    svg = so.astronomy_polar_plot_svg(size=300)
    return Response(svg, mimetype='image/svg+xml')

@trusted_bp.route('/space/ops/astronomy/targets')
def trust_space_ops_astronomy_targets():
    return jsonify(targets=so.celestial_targets())


# ── AI Library (Phase 3, source-grounded chat — Kiwix + content_index retrieval) ──

@trusted_bp.route('/librarian')
def librarian_page():
    return render_template('trusted/librarian.html')

@trusted_bp.route('/librarian/chat', methods=['POST'])
def librarian_chat():
    d = request.json or {}
    message = d.get('message', '').strip()
    if not message:
        return jsonify(error='Missing message'), 400
    prompt, sources = lib.build_context(message, tier='trusted')
    try:
        r = requests.post(LLM_URL, json={
            'model': LLM_MODEL,
            'messages': [{'role': 'user', 'content': prompt}],
            'stream': False,
        }, timeout=300)
        r.raise_for_status()
        answer = r.json()['choices'][0]['message']['content']
    except requests.exceptions.Timeout:
        return jsonify(error='The Library took too long to answer — try a shorter question.'), 504
    except (requests.exceptions.RequestException, KeyError, IndexError):
        return jsonify(error='The Library is unavailable right now.'), 502
    return jsonify(answer=answer, sources=sources)

@trusted_bp.route('/librarian/open/<int:content_id>')
def librarian_open(content_id):
    item = lib.get_content_by_id(content_id, tier='trusted')
    if not item:
        abort(404)
    return redirect(item['redirect']) if 'redirect' in item else send_file(item['file_path'])


# ── Education Portal (Phase 7) ──────────────────────────────────────────────

@trusted_bp.route('/edu')
def edu_home():
    return render_template('trusted/education.html')

@trusted_bp.route('/edu/tracks')
def edu_tracks():
    return jsonify(edu.all_tracks())

@trusted_bp.route('/edu/morse')
def edu_morse():
    return render_template('trusted/edu_morse.html')

@trusted_bp.route('/edu/waterfall')
def edu_waterfall():
    return render_template('trusted/edu_waterfall.html')
