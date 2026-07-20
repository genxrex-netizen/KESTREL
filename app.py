#!/usr/bin/env python3
import threading

from flask import Flask

from config import SECRET_KEY
from extensions import socketio
from models import init_db
import weather
import waterfall  # noqa: F401 — registers /waterfall socketio handlers on import
from blueprints.private import private_bp, agw_monitor, arduino_monitor, led_rotate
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
    # mesh_connect() no longer started here — /dev/ttyACM0 (RAK4631) is now owned
    # by the mesh-client Electron app instead (single-owner serial port, same as
    # every other USB-serial device on this box). /mesh/send and /mesh/nodes
    # still work as routes, they just report 'not connected' since mesh_iface
    # stays None.
    threading.Thread(target=arduino_monitor, daemon=True).start()
    threading.Thread(target=led_rotate, daemon=True).start()
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
