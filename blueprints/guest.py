from flask import Blueprint, render_template, abort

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
