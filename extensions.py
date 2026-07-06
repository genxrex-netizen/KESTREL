from flask_socketio import SocketIO

socketio = SocketIO(async_mode='threading', cors_allowed_origins='*')

# EMCON kill switch — flips before any /g or /t route is served
app_state = {"byod_enabled": True}
