import requests
from flask import Blueprint, render_template, abort, jsonify, request, redirect, send_file, Response

import fieldday as fd
import emcomm as ec
import spacecomms as sp
import librarian as lib
import education as edu
import connectivity
from extensions import app_state
from config import LLM_URL, LLM_MODEL

guest_bp = Blueprint('guest', __name__)

RIGHTS_BY_TIER = {"private": {"public", "licensed-personal", "restricted"},
                   "trusted": {"public", "licensed-personal"},
                   "guest":   {"public"}}


def filter_by_rights(items, tier):
    allowed = RIGHTS_BY_TIER[tier]
    return [i for i in items if i["rights"] in allowed]


@guest_bp.before_request
def check_emcon():
    if not app_state["byod_enabled"]:
        abort(503)


@guest_bp.route('/')
def home():
    return render_template('guest/index.html')


# Mirrors common_bp's unprefixed /api/connectivity -- see the matching note in blueprints/trusted.py.
# gobox-portal's nginx only proxies "/" (rewritten to /g/) and "/t/" for the WiFi AP, so a top-level
# /api/connectivity would 404 for a real Guest-tier client; this route makes it reachable at /g/.
@guest_bp.route('/api/connectivity')
def api_connectivity():
    return jsonify(connectivity.get_connectivity_status())


# ── Field Day scoreboard (Phase 2a) ─────────────────────────────────────────

@guest_bp.route('/fd')
def fd_scoreboard():
    return render_template('guest/fieldday.html')

@guest_bp.route('/fd/summary')
def fd_scoreboard_summary():
    return jsonify(fd.summary())


# ── EMCOMM read-only board (Phase 2b) ───────────────────────────────────────

@guest_bp.route('/emcomm')
def emcomm_board():
    return render_template('guest/emcomm.html')

@guest_bp.route('/emcomm/summary')
def emcomm_board_summary():
    return jsonify(ec.summary())

@guest_bp.route('/emcomm/photo/<int:entry_id>')
def emcomm_board_photo(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('photo_path'):
        abort(404)
    return send_file(ec.PHOTO_DIR / row['photo_path'])

@guest_bp.route('/emcomm/audio/<int:entry_id>')
def emcomm_board_audio(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('audio_path'):
        abort(404)
    return send_file(ec.AUDIO_DIR / row['audio_path'])


# ── Space Comms read-only board (Phase 2c) ──────────────────────────────────

@guest_bp.route('/space')
def space_board():
    return render_template('guest/space.html')

@guest_bp.route('/astronomy')
def astronomy_board():
    return render_template('guest/astronomy.html')

@guest_bp.route('/space/summary')
def space_board_summary():
    return jsonify(sp.summary())

@guest_bp.route('/space/passes')
def space_board_passes():
    return jsonify(passes=sp.next_passes(48, 10.0), satellites=sp.SATELLITES)

@guest_bp.route('/space/moon')
def space_board_moon():
    return jsonify(now=sp.moon_now(), windows=sp.moon_windows(3, 10.0))

# ── Phase 5: Space Ops guest views ──

import space_ops as so

@guest_bp.route('/space/ops/passes')
def guest_space_ops_passes():
    passes = so.get_passes(hours_ahead=24)
    return jsonify(passes=passes, tle=so.tle_status())

@guest_bp.route('/space/ops/sats')
def guest_space_ops_sats():
    d = so.db()
    rows = d.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM passes WHERE satellite_name=s.name AND aos > ?) as upcoming "
        "FROM satellites s ORDER BY s.name", (so._now(),)
    ).fetchall()
    sats = []
    for r in rows:
        s = dict(r)
        s['transponders'] = [dict(t) for t in d.execute(
            "SELECT * FROM transponders WHERE satellite_name=?", (r['name'],)
        ).fetchall()]
        sats.append(s)
    return jsonify(satellites=sats)

@guest_bp.route('/space/ops/skyscan')
def guest_space_ops_skyscan():
    return jsonify(so.skyscan_status())

# ── Phase 5.5: Astronomy Engine (guest) ──

@guest_bp.route('/space/ops/astronomy/planets')
def guest_space_ops_astronomy_planets():
    return jsonify(planets=so.get_planet_positions())

@guest_bp.route('/space/ops/astronomy/stars')
def guest_space_ops_astronomy_stars():
    return jsonify(stars=so.list_bright_stars())

@guest_bp.route('/space/ops/astronomy/identify')
def guest_space_ops_astronomy_identify():
    try:
        az = float(request.args.get('az', 0))
        el = float(request.args.get('el', 0))
    except (TypeError, ValueError):
        return jsonify(error='az and el required'), 400
    return jsonify(so.identify_celestial(az, el))

@guest_bp.route('/space/ops/astronomy/polar.svg')
def guest_space_ops_astronomy_polar():
    svg = so.astronomy_polar_plot_svg(size=300)
    return Response(svg, mimetype='image/svg+xml')

@guest_bp.route('/space/ops/astronomy/skyscan')
def guest_space_ops_astronomy_skyscan():
    return jsonify(so.astronomy_skyscan_status())

@guest_bp.route('/space/ops/astronomy/targets')
def guest_space_ops_astronomy_targets():
    return jsonify(targets=so.celestial_targets())


# ── AI Library (Phase 3, source-grounded chat — Kiwix + content_index retrieval) ──

@guest_bp.route('/librarian')
def librarian_page():
    return render_template('guest/librarian.html')

@guest_bp.route('/librarian/chat', methods=['POST'])
def librarian_chat():
    d = request.json or {}
    message = d.get('message', '').strip()
    if not message:
        return jsonify(error='Missing message'), 400
    prompt, sources = lib.build_context(message, tier='guest')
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

@guest_bp.route('/librarian/open/<int:content_id>')
def librarian_open(content_id):
    item = lib.get_content_by_id(content_id, tier='guest')
    if not item:
        abort(404)
    return redirect(item['redirect']) if 'redirect' in item else send_file(item['file_path'])


# ── Education Portal (Phase 7) ──────────────────────────────────────────────

@guest_bp.route('/edu')
def edu_home():
    return render_template('guest/education.html')

@guest_bp.route('/edu/tracks')
def edu_tracks():
    return jsonify(edu.all_tracks())

@guest_bp.route('/edu/morse')
def edu_morse():
    return render_template('guest/edu_morse.html')

@guest_bp.route('/edu/waterfall')
def edu_waterfall():
    return render_template('guest/edu_waterfall.html')
