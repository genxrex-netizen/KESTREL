import secrets

from flask import Blueprint, request

from auth import require_tier
from models import db, now, now_plus, set_state
from extensions import app_state, socketio

admin_bp = Blueprint('admin', __name__)

ACTIVITY_MODES = ('none', 'fieldday', 'emcomm', 'space')


@admin_bp.route('/codes/issue', methods=['POST'])
@require_tier('private')
def issue_code():
    code = secrets.token_urlsafe(6)
    db.execute("INSERT INTO trusted_codes (code, issued_at, expires_at, device_label) VALUES (?,?,?,?)",
               (code, now(), now_plus(hours=24), request.form.get('label', '')))
    db.commit()
    return {"code": code}


@admin_bp.route('/codes/revoke/<code>', methods=['POST'])
@require_tier('private')
def revoke_code(code):
    db.execute("UPDATE trusted_codes SET revoked=1 WHERE code=?", (code,))
    db.commit()
    return {"ok": True}


@admin_bp.route('/emcon', methods=['POST'])
@require_tier('private')
def emcon_toggle():
    app_state["byod_enabled"] = not app_state["byod_enabled"]
    return {"byod_enabled": app_state["byod_enabled"]}


@admin_bp.route('/activity/mode', methods=['POST'])
@require_tier('private')
def set_activity_mode():
    d = request.get_json(silent=True) or request.form
    mode = (d.get('mode') or 'none').strip()
    if mode not in ACTIVITY_MODES:
        return {"error": "invalid mode"}, 400
    set_state('mode', mode)
    socketio.emit('activity_mode', {'mode': mode})
    return {"mode": mode}
