import secrets
from pathlib import Path

MYCALL      = "KO4KKS-5"
AGW_HOST    = "127.0.0.1"
AGW_PORT    = 8010
KISS_HOST   = "127.0.0.1"
KISS_PORT   = 8001
LLM_URL     = "http://127.0.0.1:8000/v1/chat/completions"
LLM_MODEL   = "qwen2.5-coder:1.5b"
MESH_PORT   = "/dev/ttyACM0"
ARDUINO_PORT = "/dev/ttyUSB1"
ARDUINO_BAUD = 9600

# Phase 7 "hear yourself on the waterfall" demo — the box's idle webcam mic,
# deliberately NOT the Digirig/CM108 (that device is held exclusive by
# direwolf.service; a second concurrent arecord open fails "Device or
# resource busy" — confirmed directly, not assumed).
WATERFALL_AUDIO_DEVICE = "plughw:CARD=SPCA6350,DEV=0"

# EMCOMM log photo/audio-note capture (Phase 2b) — same physical SPCA6350
# webcam as WATERFALL_AUDIO_DEVICE above (video side). Only opened for the
# moment it takes to grab a snapshot/clip, so it doesn't fight the waterfall
# demo except during the rare overlap of both firing at once (surfaced to the
# user as a capture error, not silently retried).
EMCOMM_WEBCAM_DEVICE = "/dev/video0"

STATION_GRID     = "EL99mc"
STATION_ELEV_M    = 10
SPACE_DATA_DIR    = Path(__file__).parent / "space_data"

# Phase 8 digipeater controls — live config is root-owned (644), the app
# stages an updated copy under data/ for the operator to apply manually
# (same sudo-gated pattern as every service restart on this box).
DIREWOLF_CONF_PATH   = Path("/etc/direwolf.conf")
DIREWOLF_STAGED_PATH = Path(__file__).parent / "data" / "direwolf-staged.conf"

_SECRET_KEY_PATH = Path(__file__).parent / ".secret_key"
if not _SECRET_KEY_PATH.exists():
    _SECRET_KEY_PATH.write_text(secrets.token_hex(32))
SECRET_KEY = _SECRET_KEY_PATH.read_text().strip()
