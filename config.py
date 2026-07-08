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
ARDUINO_PORT = "/dev/ttyUSB0"
ARDUINO_BAUD = 9600

STATION_GRID     = "EL99mc"
STATION_ELEV_M    = 10
SPACE_DATA_DIR    = Path(__file__).parent / "space_data"

_SECRET_KEY_PATH = Path(__file__).parent / ".secret_key"
if not _SECRET_KEY_PATH.exists():
    _SECRET_KEY_PATH.write_text(secrets.token_hex(32))
SECRET_KEY = _SECRET_KEY_PATH.read_text().strip()
