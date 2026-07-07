from flask import Blueprint, render_template, abort, jsonify

import fieldday as fd
import emcomm as ec
import spacecomms as sp
from extensions import app_state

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


# ── Space Comms read-only board (Phase 2c) ──────────────────────────────────

@guest_bp.route('/space')
def space_board():
    return render_template('guest/space.html')

@guest_bp.route('/space/summary')
def space_board_summary():
    return jsonify(sp.summary())

@guest_bp.route('/space/passes')
def space_board_passes():
    return jsonify(passes=sp.next_passes(48, 10.0), satellites=sp.SATELLITES)

@guest_bp.route('/space/moon')
def space_board_moon():
    return jsonify(now=sp.moon_now(), windows=sp.moon_windows(3, 10.0))
