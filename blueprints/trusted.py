from flask import Blueprint, request, redirect, url_for, abort, render_template, session

from models import db, now
from extensions import app_state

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
