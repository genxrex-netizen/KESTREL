from flask import Blueprint, jsonify

from models import get_state

common_bp = Blueprint('common', __name__)


@common_bp.route('/activity/mode')
def activity_mode():
    return jsonify(mode=get_state('mode', 'none'))
