#!/usr/bin/env python3
import threading

from flask import Flask

from config import SECRET_KEY
from extensions import socketio
from models import init_db
import weather
import waterfall  # noqa: F401 — registers /waterfall socketio handlers on import
from blueprints.private import private_bp, agw_monitor, mesh_connect, arduino_monitor
from blueprints.trusted import trusted_bp
from blueprints.guest import guest_bp
from blueprints.admin import admin_bp
from blueprints.common import common_bp


def create_app():
    app = Flask(__name__)
    app.secret_key = SECRET_KEY
    init_db()
    weather.seed_climatology()
    socketio.init_app(app)
    app.register_blueprint(private_bp)              # same URLs as today
    app.register_blueprint(trusted_bp, url_prefix="/t")
    app.register_blueprint(guest_bp, url_prefix="/g")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(common_bp)
    return app


app = create_app()

if __name__ == '__main__':
    threading.Thread(target=agw_monitor, daemon=True).start()
    threading.Thread(target=mesh_connect, daemon=True).start()
    threading.Thread(target=arduino_monitor, daemon=True).start()
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
