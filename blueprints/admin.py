import secrets

from flask import Blueprint, request

from auth import require_tier
from models import db, now, now_plus
from extensions import app_state

admin_bp = Blueprint('admin', __name__)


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
