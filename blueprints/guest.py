from flask import Blueprint, render_template, abort, jsonify

import fieldday as fd
import emcomm as ec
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
