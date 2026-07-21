import struct, socket, threading, time
import re, subprocess, logging
from pathlib import Path
import requests
from flask import Blueprint, request, jsonify, render_template, Response, abort, redirect, send_file

import fieldday as fd
import emcomm as ec
import spacecomms as sp
import weather as wx
import led
import librarian as lib
import aprs_store as aprs
import direwolf_config as dwc
import sms
import wx_sms
from extensions import socketio
from config import MYCALL, KISS_HOST, KISS_PORT, LLM_URL, LLM_MODEL, MESH_PORT, ARDUINO_PORT, ARDUINO_BAUD

private_bp = Blueprint('private', __name__)

MAPS_DIR = Path(__file__).parent.parent / "data" / "maps"

# ── AGWPE ─────────────────────────────────────────────────────────────────

def agw_frame(kind, call_from='', call_to='', data=b'', port=0, pid=0):
    hdr  = struct.pack('<BBBB', port, 0, 0, 0)
    hdr += struct.pack('<BBBB', ord(kind), 0, pid, 0)
    hdr += call_from.encode().ljust(10, b'\x00')[:10]
    hdr += call_to.encode().ljust(10, b'\x00')[:10]
    hdr += struct.pack('<I', len(data))
    hdr += b'\x00\x00\x00\x00'
    return hdr + data

def agw_recv_all(sock, n):
    buf = b''
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError('AGW socket closed')
        buf += chunk
    return buf

_PKT_RE = re.compile(r'^\[0[L.H]\d*\]\s+(.+?)>([^:]+):(.*)$')

def agw_monitor():
    log = logging.getLogger('agw')
    while True:
        try:
            proc = subprocess.Popen(
                ['journalctl', '-fu', 'direwolf', '--output=cat', '-n', '0'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
            log.warning('Direwolf journal tailer started')
            for line in proc.stdout:
                m = _PKT_RE.match(line.strip())
                if m:
                    call_from, dest_and_path, info = m.group(1), m.group(2), m.group(3)
                    info = info.strip()
                    path_parts = dest_and_path.split(',')
                    call_to = path_parts[0]
                    path = ','.join(path_parts[1:])
                    direction = 'tx' if call_from.upper() == MYCALL.upper() else 'rx'
                    if direction == 'rx':
                        wx_fields = wx.parse_aprs_wx(info)
                        if wx_fields:
                            wx.log_reading(**wx_fields, source='aprs', source_id=call_from.upper(),
                                            tier=2, logged_by='aprs-rx')
                    row = aprs.log_packet(call_from, direction, path, line.strip(), info)
                    socketio.emit('aprs', {
                        **row,
                        'from': call_from,
                        'to':   call_to,
                        'data': info,
                        'ts':   time.strftime('%H:%M:%S'),
                    })
        except Exception as e:
            log.warning('Journal tailer error: %s — retrying in 5s', e)
            time.sleep(5)

# ── Meshtastic ────────────────────────────────────────────────────────────

mesh_iface = None
mesh_lock  = threading.Lock()

def mesh_on_receive(packet, interface=None):
    try:
        decoded = packet.get('decoded', {})
        msg     = decoded.get('text', '')
        fr      = packet.get('fromId', '?')
        to      = packet.get('toId', '^all')
        snr     = packet.get('rxSnr', '')
        socketio.emit('mesh', {
            'from': fr, 'to': to, 'msg': msg,
            'snr': snr, 'ts': time.strftime('%H:%M:%S'),
        })
    except Exception:
        pass

def mesh_connect():
    global mesh_iface
    while True:
        try:
            import meshtastic.serial_interface
            from pubsub import pub
            with mesh_lock:
                if mesh_iface:
                    try: mesh_iface.close()
                    except Exception: pass
                iface = meshtastic.serial_interface.SerialInterface(MESH_PORT)
                pub.subscribe(mesh_on_receive, 'meshtastic.receive')
                mesh_iface = iface
            iface.waitForConfig()
            # Keep alive — reconnect if closed
            while not iface.isConnected:
                time.sleep(2)
            time.sleep(30)  # poll alive
        except Exception:
            time.sleep(10)

# ── Arduino Nano sensor ingest (BME280 + AS3935, Phase 4/6) ────────────────
# Separate USB-serial device from the Meshtastic node above (FTDI FT232 vs
# the RAK4631's CDC-ACM) — confirmed via `udevadm`/`lsusb` before wiring this
# up, no port conflict. Same reconnect-on-failure shape as mesh_connect().

arduino_ser  = None
arduino_lock = threading.Lock()

def arduino_monitor():
    global arduino_ser
    log = logging.getLogger('arduino')
    while True:
        try:
            import serial
            with serial.Serial(ARDUINO_PORT, ARDUINO_BAUD, timeout=5) as ser:
                with arduino_lock:
                    arduino_ser = ser
                log.warning('Arduino serial monitor started on %s', ARDUINO_PORT)
                while True:
                    raw = ser.readline()
                    if not raw:
                        continue
                    line = raw.decode('ascii', errors='ignore')
                    fields = wx.parse_arduino_line(line)
                    if fields:
                        wx.log_reading(**fields, source='arduino', tier=1, logged_by='arduino-nano')
                        if fields.get('lightning_strikes'):
                            led.trigger_lightning_alert()
                            if arduino_send_line(f'ALERT:{led.LIGHTNING_ALERT_WIRE}'):
                                socketio.emit('led', {'key': 'lightning_alert', 'text': led.LIGHTNING_ALERT_TEXT, 'ts': time.strftime('%H:%M:%S')})
                            else:
                                log.warning('Lightning strike detected but Nano write failed')
        except Exception as e:
            log.warning('Arduino serial error: %s — retrying in 10s', e)
            with arduino_lock:
                arduino_ser = None
            time.sleep(10)

def arduino_send_line(text):
    """Write one command line (e.g. 'LINE2:...') to the Nano over the same
    serial connection arduino_monitor() already holds open for reading —
    a second concurrent open of /dev/ttyUSB1 is exactly the kind of port
    contention that corrupted this same device's stream before (see the
    gobox-cell root-cause from Phase 4), so this reuses the one connection
    rather than opening its own."""
    with arduino_lock:
        if not arduino_ser:
            return False
        try:
            arduino_ser.write((text + '\n').encode('ascii', errors='replace'))
        except Exception:
            return False
    return True

# ── LED matrix (Phase 6 Wave 2) ─────────────────────────────────────────────

def led_rotate():
    log = logging.getLogger('led')
    was_alert_active = False
    while True:
        alert_active = led.lightning_alert_active()
        if was_alert_active and not alert_active:
            arduino_send_line('NOALERT') # hold just expired -- switch the Nano back to its normal two-line display
            socketio.emit('led', {'key': 'lightning_alert_clear', 'text': '', 'ts': time.strftime('%H:%M:%S')})
        was_alert_active = alert_active

        settings = led.get_settings()
        if not settings['running'] or alert_active:
            time.sleep(3)
            continue
        result = led.render_next()
        if result:
            key, text = result
            if arduino_send_line(f'LINE2:{text}'):
                socketio.emit('led', {'key': key, 'text': text, 'ts': time.strftime('%H:%M:%S')})
            else:
                log.warning('LED rotation: Nano not connected, skipped [%s]', key)
        time.sleep(max(5, settings['interval_s']))

# ── KISS / AX.25 ──────────────────────────────────────────────────────────

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD

def kiss_escape(data):
    out = []
    for b in data:
        if b == FEND:   out += [FESC, TFEND]
        elif b == FESC: out += [FESC, TFESC]
        else:           out.append(b)
    return bytes(out)

def ax25_addr(callsign, ssid=0, last=False):
    call = callsign.upper().split('-')[0][:6].ljust(6)
    encoded = bytes(ord(c) << 1 for c in call)
    ssid_byte = 0x60 | ((ssid & 0xF) << 1) | (0x01 if last else 0x00)
    return encoded + bytes([ssid_byte])

def build_ax25_ui(src, dst, info, via=None):
    via = via or []
    src_parts = src.upper().split('-')
    dst_parts = dst.upper().split('-')
    src_call, src_ssid = src_parts[0], int(src_parts[1]) if len(src_parts) > 1 else 0
    dst_call, dst_ssid = dst_parts[0], int(dst_parts[1]) if len(dst_parts) > 1 else 0

    addrs  = ax25_addr(dst_call, dst_ssid)
    is_last = len(via) == 0
    addrs += ax25_addr(src_call, src_ssid, last=is_last)
    for i, v in enumerate(via):
        vp = v.upper().split('-')
        addrs += ax25_addr(vp[0], int(vp[1]) if len(vp) > 1 else 0, last=(i == len(via) - 1))

    return addrs + bytes([0x03, 0xF0]) + info.encode('ascii', errors='replace')

def kiss_send(frame_bytes):
    payload = bytes([FEND, 0x00]) + kiss_escape(frame_bytes) + bytes([FEND])
    s = socket.socket()
    s.settimeout(5)
    s.connect((KISS_HOST, KISS_PORT))
    s.sendall(payload)
    s.close()

def _to_aprs_lat(lat):
    hemi = 'N' if lat >= 0 else 'S'
    a = abs(lat)
    deg = int(a)
    minutes = (a - deg) * 60
    return f'{deg:02d}{minutes:05.2f}{hemi}'

def _to_aprs_lon(lon):
    hemi = 'E' if lon >= 0 else 'W'
    a = abs(lon)
    deg = int(a)
    minutes = (a - deg) * 60
    return f'{deg:03d}{minutes:05.2f}{hemi}'

_msg_seq = 0
_msg_seq_lock = threading.Lock()

def _next_msg_seq():
    global _msg_seq
    with _msg_seq_lock:
        _msg_seq = (_msg_seq % 999) + 1
        return _msg_seq

def aprs_msg_info(src, dst, msg, num=None):
    if num is None:
        num = _next_msg_seq()
    # No trailing '}' — matches aprs-ack.py's own inbound regex and
    # classify_packet's msg_num extraction, both of which expect the message-ID
    # suffix to end the info field with no closing brace. The previous
    # '{{{num:03d}}}' emitted a spurious trailing '}' ('{001}' instead of
    # '{001'), which is why outbound messages never got a msg_num parsed back
    # out — found via the first live ack-tracking round trip.
    return f':{dst.upper()[:9].ljust(9)}:{msg}{{{num:03d}'

# ── Weather (Phase 4) ────────────────────────────────────────────────────

def _wx_field(v):
    return '...' if v is None else f'{int(round(v)):03d}'

def _wx_temp(v):
    if v is None:
        return '...'
    v = int(round(v))
    return f'{v:03d}' if v >= 0 else f'-{abs(v):02d}'

def aprs_wx_info(wind_dir=None, wind_speed=None, gust=None, temp_f=None,
                  rain_1h=None, rain_24h=None, rain_midnight=None,
                  humidity=None, pressure_mb=None, comment=''):
    """APRS positionless weather report (APRS101 ch.12): _DDHHMM + wind/temp/rain/etc.
    Wind dir/speed/temp are always present per spec (dots if unknown); the rest
    are real-world-optional fields, omitted entirely when not available rather
    than dot-filled — matches common encoder behavior (aprx/Xastir) and keeps
    the packet parseable by aprslib, which chokes on some dotted optional fields.
    """
    info = f'_{time.strftime("%d%H%M", time.gmtime())}{_wx_field(wind_dir)}/{_wx_field(wind_speed)}'
    if gust is not None:
        info += f'g{_wx_field(gust)}'
    info += f't{_wx_temp(temp_f)}'
    if rain_1h is not None:
        info += f'r{_wx_field(rain_1h * 100)}'
    if rain_24h is not None:
        info += f'p{_wx_field(rain_24h * 100)}'
    if rain_midnight is not None:
        info += f'P{_wx_field(rain_midnight * 100)}'
    if humidity is not None:
        info += f'h{0 if round(humidity) >= 100 else round(humidity):02d}'
    if pressure_mb is not None:
        info += f'b{round(pressure_mb * 10):05d}'
    if comment:
        info += comment
    return info

# ── Routes ────────────────────────────────────────────────────────────────

@private_bp.route('/')
def index():
    return render_template('private/index.html')

@private_bp.route('/send', methods=['POST'])
def send_aprs():
    d = request.json or {}
    dst = d.get('to', '').strip().upper()
    msg = d.get('msg', '').strip()
    path = d.get('path', 'WIDE1-1,WIDE2-1')
    if not dst or not msg:
        return jsonify(error='Missing to or msg'), 400
    via = [v for v in path.split(',') if v.strip()] if path else []
    info  = aprs_msg_info(MYCALL, dst, msg)
    frame = build_ax25_ui(MYCALL, 'APRS', info, via=via)
    kiss_send(frame)
    return jsonify(ok=True)

@private_bp.route('/aprs/send_position', methods=['POST'])
def send_aprs_position():
    d = request.json or {}
    try:
        lat = float(d.get('lat'))
        lon = float(d.get('lon'))
    except (TypeError, ValueError):
        return jsonify(error='lat/lon required'), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify(error='lat/lon out of range'), 400
    symbol_table = (d.get('symbol_table') or '/')[:1]
    symbol_code = (d.get('symbol_code') or '-')[:1]
    comment = (d.get('comment') or '').strip().replace('\n', ' ').replace('\r', '')[:67]
    aprs_lat, aprs_lon = _to_aprs_lat(lat), _to_aprs_lon(lon)
    info = f'!{aprs_lat}{symbol_table}{aprs_lon}{symbol_code}{comment}'
    frame = build_ax25_ui(MYCALL, 'APRS', info, via=['WIDE1-1', 'WIDE2-1'])
    kiss_send(frame)
    return jsonify(ok=True, aprs_lat=aprs_lat, aprs_lon=aprs_lon)

@private_bp.route('/aprs/geocode')
def aprs_geocode():
    q = (request.args.get('q') or '').strip()
    if len(q) < 3:
        return jsonify(error='query too short'), 400
    try:
        r = requests.get('https://nominatim.openstreetmap.org/search',
                          params={'q': q, 'format': 'json', 'limit': 1},
                          headers={'User-Agent': 'KO4KKS-GoBox/1.0 (ham radio station config)'},
                          timeout=10)
        r.raise_for_status()
        results = r.json()
    except requests.exceptions.RequestException as e:
        return jsonify(error=str(e)), 502
    if not results:
        return jsonify(error='address not found'), 404
    top = results[0]
    return jsonify(lat=float(top['lat']), lon=float(top['lon']), display_name=top.get('display_name', ''))

@private_bp.route('/aprs/packets')
def aprs_packets():
    limit = request.args.get('limit', 100, type=int)
    callsign = request.args.get('callsign')
    return jsonify(packets=aprs.list_recent(limit, callsign))

@private_bp.route('/aprs/stations')
def aprs_stations():
    return jsonify(stations=aprs.list_stations())

@private_bp.route('/aprs/stations/<callsign>')
def aprs_station_detail(callsign):
    data = aprs.station_detail(callsign)
    if data is None:
        return jsonify(error='station not found in last 24h'), 404
    return jsonify(data)

@private_bp.route('/aprs/positions')
def aprs_positions():
    hours = request.args.get('hours', 24, type=int)
    return jsonify(positions=aprs.list_positions(hours))

@private_bp.route('/aprs/threads')
def aprs_threads():
    hours = request.args.get('hours', 24, type=int)
    limit = request.args.get('limit', 100, type=int)
    return jsonify(threads=aprs.list_threads(hours, limit))

@private_bp.route('/data/maps/<path:filename>')
def map_tiles(filename):
    # send_file's default conditional=True serves Range requests (206
    # Partial Content) — required by the PMTiles reader, which fetches
    # only the byte ranges it needs rather than the whole ~100MB archive.
    path = (MAPS_DIR / filename).resolve()
    if MAPS_DIR.resolve() not in path.parents or not path.is_file():
        abort(404)
    return send_file(path)

@private_bp.route('/direwolf/status')
def direwolf_status():
    try:
        return jsonify(dwc.status())
    except FileNotFoundError:
        return jsonify(error='direwolf.conf not found'), 500

@private_bp.route('/direwolf/digipeat', methods=['POST'])
def direwolf_digipeat():
    d = request.json or {}
    enabled = bool(d.get('enabled'))
    try:
        dwc.stage_config(enabled)
    except FileNotFoundError:
        return jsonify(error='direwolf.conf not found'), 500
    return jsonify(ok=True, **dwc.status())

@private_bp.route('/wx/send', methods=['POST'])
def send_wx():
    d = request.json or {}
    wx.log_reading(
        wind_dir=d.get('wind_dir'), wind_speed=d.get('wind_speed'), gust=d.get('gust'),
        temp_f=d.get('temp_f'), rain_1h=d.get('rain_1h'), rain_24h=d.get('rain_24h'),
        rain_midnight=d.get('rain_midnight'), humidity=d.get('humidity'),
        pressure_mb=d.get('pressure_mb'), source='manual', logged_by='private',
    )
    info = aprs_wx_info(
        wind_dir=d.get('wind_dir'), wind_speed=d.get('wind_speed'), gust=d.get('gust'),
        temp_f=d.get('temp_f'), rain_1h=d.get('rain_1h'), rain_24h=d.get('rain_24h'),
        rain_midnight=d.get('rain_midnight'), humidity=d.get('humidity'),
        pressure_mb=d.get('pressure_mb'), comment=(d.get('comment') or '').strip(),
    )
    frame = build_ax25_ui(MYCALL, 'APRS', info, via=['WIDE1-1', 'WIDE2-1'])
    kiss_send(frame)
    return jsonify(ok=True, info=info)

@private_bp.route('/wx/history')
def wx_history():
    hours = request.args.get('hours', 72, type=int)
    return jsonify(hourly=wx.hourly_history(hours), readings=wx.list_readings(20))

@private_bp.route('/wx/forecast')
def wx_forecast():
    return jsonify(wx.forecast())

@private_bp.route('/wx/narrative')
def wx_narrative():
    prompt = wx.narrative_prompt()
    if not prompt:
        return jsonify(available=False, reason='No readings logged yet.')
    try:
        r = requests.post(LLM_URL, json={
            'model': LLM_MODEL,
            'messages': [{'role': 'user', 'content': prompt}],
            'stream': False,
        }, timeout=300)
        r.raise_for_status()
    except requests.exceptions.Timeout:
        return jsonify(available=False, reason='The forecast model took too long to respond.'), 504
    except requests.exceptions.RequestException:
        return jsonify(available=False, reason='The forecast model is unavailable right now.'), 502
    body = r.json()
    text = body.get('choices', [{}])[0].get('message', {}).get('content', '').strip()
    return jsonify(available=True, narrative=text)

@private_bp.route('/wx/sms/pull', methods=['POST'])
def wx_sms_pull():
    d = request.json or {}
    kind = (d.get('kind') or 'metar').strip().lower()
    station = (d.get('station') or wx_sms.DEFAULT_STATION).strip().upper()
    if kind not in ('metar', 'taf'):
        return jsonify(error="kind must be 'metar' or 'taf'"), 400
    fn = wx_sms.request_metar if kind == 'metar' else wx_sms.request_taf
    row, err = fn(station)
    if err:
        return jsonify(error=err, sms=row), 502
    return jsonify(ok=True, sms=row)

@private_bp.route('/wx/sms/products')
def wx_sms_products():
    kind = request.args.get('kind')
    limit = request.args.get('limit', 20, type=int)
    return jsonify(products=wx_sms.list_products(kind, limit))

@private_bp.route('/led/send', methods=['POST'])
def led_send():
    d = request.json or {}
    line = (d.get('line') or 'line2').strip().lower()
    text = (d.get('text') or '').strip()
    if not text:
        return jsonify(error='Missing text'), 400
    if line not in ('msg', 'line2', 'alert'):
        return jsonify(error="line must be 'msg', 'line2', or 'alert'"), 400
    limit = {'msg': 48, 'line2': 220, 'alert': 64}[line]
    text = text[:limit]
    prefix = {'msg': 'MSG:', 'line2': 'LINE2:', 'alert': 'ALERT:'}[line]
    if not arduino_send_line(f'{prefix}{text}'):
        return jsonify(error='Nano not connected'), 503
    if line == 'alert':
        led.trigger_lightning_alert() # reuse the same hold/auto-clear timer as a real strike, so a manual test doesn't get stuck in full-screen mode forever
    if line in ('line2', 'alert'):
        socketio.emit('led', {'key': 'manual', 'text': text, 'ts': time.strftime('%H:%M:%S')})
    return jsonify(ok=True, sent=text)

@private_bp.route('/led/providers')
def led_providers():
    return jsonify(providers=[{'key': k, 'label': v['label']} for k, v in led.PROVIDERS.items()])

@private_bp.route('/led/settings', methods=['GET', 'POST'])
def led_settings():
    if request.method == 'POST':
        d = request.json or {}
        led.set_settings(enabled=d.get('enabled'), interval_s=d.get('interval_s'), running=d.get('running'))
    return jsonify(led.get_settings())

@private_bp.route('/led/brightness', methods=['POST'])
def led_brightness():
    d = request.json or {}
    try:
        percent = int(d.get('percent'))
    except (TypeError, ValueError):
        return jsonify(error='percent must be an integer'), 400
    settings = led.set_settings(brightness=percent)
    if not arduino_send_line(f"BRIGHT:{settings['brightness']}"):
        return jsonify(error='Nano not connected'), 503
    return jsonify(ok=True, brightness=settings['brightness'])

@private_bp.route('/llm', methods=['POST'])
def llm():
    d = request.json or {}
    prompt = d.get('prompt', '').strip()
    if not prompt:
        return jsonify(error='Missing prompt'), 400
    context_prompt, sources = lib.build_context(prompt, tier='private')
    try:
        r = requests.post(LLM_URL, json={
            'model': LLM_MODEL,
            'messages': [{'role': 'user', 'content': context_prompt}],
            'stream': False,
        }, timeout=300)
        r.raise_for_status()
    except requests.exceptions.Timeout:
        return jsonify(error='The Library took too long to answer — try a shorter question.'), 504
    except requests.exceptions.RequestException:
        return jsonify(error='The Library is unavailable right now.'), 502
    body = r.json()
    body['sources'] = sources
    return jsonify(body)

@private_bp.route('/librarian/open/<int:content_id>')
def librarian_open(content_id):
    item = lib.get_content_by_id(content_id, tier='private')
    if not item:
        abort(404)
    return redirect(item['redirect']) if 'redirect' in item else send_file(item['file_path'])

@private_bp.route('/mesh/send', methods=['POST'])
def mesh_send():
    d   = request.json or {}
    msg = d.get('msg', '').strip()
    dst = d.get('to', '^all').strip() or '^all'
    if not msg:
        return jsonify(error='Missing msg'), 400
    with mesh_lock:
        if not mesh_iface:
            return jsonify(error='Mesh not connected'), 503
        dest = None if dst == '^all' else dst
        mesh_iface.sendText(msg, destinationId=dest)
    return jsonify(ok=True)

@private_bp.route('/mesh/nodes')
def mesh_nodes():
    with mesh_lock:
        if not mesh_iface:
            return jsonify(nodes=[])
        nodes = []
        for n in (mesh_iface.nodes or {}).values():
            u = n.get('user', {})
            p = n.get('position', {})
            m = n.get('deviceMetrics', {})
            nodes.append({
                'id':       u.get('id', '?'),
                'name':     u.get('longName', '?'),
                'short':    u.get('shortName', '?'),
                'snr':      n.get('snr', ''),
                'last':     n.get('lastHeard', ''),
                'bat':      m.get('batteryLevel', ''),
                'lat':      p.get('latitude', ''),
                'lon':      p.get('longitude', ''),
            })
        return jsonify(nodes=nodes)

@private_bp.route('/callsign/<call>')
def callsign_lookup(call):
    try:
        r = requests.get(f'https://www.hamdb.org/ws/{call.upper()}/json', timeout=10)
        return jsonify(r.json())
    except Exception as e:
        return jsonify(error=str(e)), 500

# ── Service status endpoints ───────────────────────────────────────────────

def svc_active(name):
    r = subprocess.run(['systemctl', 'is-active', name], capture_output=True, text=True)
    return r.stdout.strip() == 'active'

for svc in ('direwolf','aprs-ack','hailo-ollama','openwebui','kiwix','calibre','jellyfin','nginx'):
    def make_route(s):
        @private_bp.route(f'/status/{s}', endpoint=f'status_{s.replace("-","_")}')
        def route():
            return jsonify(active=svc_active(s))
    make_route(svc)

# ── Field Day (Phase 2a) ────────────────────────────────────────────────────

@private_bp.route('/fd/settings', methods=['GET', 'POST'])
def fd_settings():
    if request.method == 'POST':
        d = request.json or {}
        fd.set_settings(d.get('station_call', ''), d.get('station_class', ''), d.get('station_section', ''))
    return jsonify(fd.get_settings())

@private_bp.route('/fd/qso', methods=['GET', 'POST'])
def fd_qso():
    if request.method == 'POST':
        d = request.json or {}
        callsign = d.get('callsign', '').strip()
        band = d.get('band', '').strip()
        mode = d.get('mode', '').strip()
        if not callsign or not band or not mode:
            return jsonify(error='Missing callsign, band, or mode'), 400
        row = fd.log_qso(callsign, band, mode, d.get('their_class', ''), d.get('their_section', ''), 'private')
        socketio.emit('fd_qso', row)
        return jsonify(row)
    return jsonify(qsos=fd.list_qsos())

@private_bp.route('/fd/qso/<int:qso_id>', methods=['DELETE'])
def fd_qso_delete(qso_id):
    fd.delete_qso(qso_id)
    socketio.emit('fd_qso_deleted', {'id': qso_id})
    return jsonify(ok=True)

@private_bp.route('/fd/summary')
def fd_summary():
    return jsonify(fd.summary())

@private_bp.route('/fd/export/adif')
def fd_export_adif():
    return Response(fd.export_adif(), mimetype='text/plain',
                     headers={'Content-Disposition': 'attachment; filename=fieldday.adi'})

@private_bp.route('/fd/export/cabrillo')
def fd_export_cabrillo():
    return Response(fd.export_cabrillo(), mimetype='text/plain',
                     headers={'Content-Disposition': 'attachment; filename=fieldday.log'})

# ── EMCOMM Deployment Log (Phase 2b) ────────────────────────────────────────

@private_bp.route('/emcomm/incident', methods=['GET', 'POST'])
def emcomm_incident():
    if request.method == 'POST':
        d = request.json or {}
        ec.set_incident(d.get('incident_name', ''), d.get('op_period', ''), d.get('position', ''), d.get('tactical_callsign', ''))
    return jsonify(ec.get_incident())

@private_bp.route('/emcomm/log', methods=['GET', 'POST'])
def emcomm_log_route():
    if request.method == 'POST':
        d = request.json or {}
        entry = (d.get('entry') or '').strip()
        if not entry:
            return jsonify(error='Missing entry'), 400
        row = ec.log_activity(entry, 'private')
        socketio.emit('emcomm_log', row)
        return jsonify(row)
    return jsonify(log=ec.list_activity())

@private_bp.route('/emcomm/log/<int:entry_id>', methods=['DELETE'])
def emcomm_log_delete(entry_id):
    ec.delete_activity(entry_id)
    socketio.emit('emcomm_log_deleted', {'id': entry_id})
    return jsonify(ok=True)

@private_bp.route('/emcomm/photo', methods=['POST'])
def emcomm_snap_photo():
    try:
        row = ec.capture_photo_entry('private')
    except RuntimeError as e:
        return jsonify(error=str(e)), 500
    socketio.emit('emcomm_log', row)
    return jsonify(row)

@private_bp.route('/emcomm/audio', methods=['POST'])
def emcomm_record_audio():
    try:
        row = ec.capture_audio_entry('private')
    except RuntimeError as e:
        return jsonify(error=str(e)), 500
    socketio.emit('emcomm_log', row)
    return jsonify(row)

@private_bp.route('/emcomm/photo/<int:entry_id>')
def emcomm_photo_file(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('photo_path'):
        abort(404)
    return send_file(ec.PHOTO_DIR / row['photo_path'])

@private_bp.route('/emcomm/audio/<int:entry_id>')
def emcomm_audio_file(entry_id):
    row = ec.get_activity(entry_id)
    if not row or not row.get('audio_path'):
        abort(404)
    return send_file(ec.AUDIO_DIR / row['audio_path'])

@private_bp.route('/emcomm/message', methods=['GET', 'POST'])
def emcomm_message_route():
    if request.method == 'POST':
        d = request.json or {}
        msg_to = (d.get('msg_to') or '').strip()
        msg_from = (d.get('msg_from') or '').strip()
        subject = (d.get('subject') or '').strip()
        body = (d.get('body') or '').strip()
        if not msg_to or not msg_from or not body:
            return jsonify(error='Missing to, from, or message'), 400
        row = ec.create_message(msg_to, msg_from, subject, body, 'private')
        socketio.emit('emcomm_message', row)
        return jsonify(row)
    return jsonify(messages=ec.list_messages())

@private_bp.route('/emcomm/message/<int:msg_id>/status', methods=['POST'])
def emcomm_message_status(msg_id):
    d = request.json or {}
    status = (d.get('status') or '').strip()
    row = ec.set_message_status(msg_id, status)
    if not row:
        return jsonify(error='Invalid status'), 400
    socketio.emit('emcomm_message', row)
    return jsonify(row)

@private_bp.route('/emcomm/message/<int:msg_id>', methods=['DELETE'])
def emcomm_message_delete(msg_id):
    ec.delete_message(msg_id)
    socketio.emit('emcomm_message_deleted', {'id': msg_id})
    return jsonify(ok=True)

@private_bp.route('/sms/message', methods=['GET', 'POST'])
def sms_message_route():
    if request.method == 'POST':
        d = request.json or {}
        phone = (d.get('phone') or '').strip()
        body = (d.get('body') or '').strip()
        if not phone or not body:
            return jsonify(error='Missing phone or message'), 400
        row, err = sms.create_outbound(phone, body, 'private')
        socketio.emit('sms_message', row)
        if err:
            return jsonify(row=row, error=err), 502
        return jsonify(row)
    return jsonify(messages=sms.list_messages())

@private_bp.route('/emcomm/summary')
def emcomm_summary():
    return jsonify(ec.summary())

@private_bp.route('/emcomm/export/ics214')
def emcomm_export_ics214():
    return Response(ec.export_ics214(), mimetype='text/plain',
                     headers={'Content-Disposition': 'attachment; filename=ics214.txt'})

@private_bp.route('/emcomm/export/ics213')
def emcomm_export_ics213():
    return Response(ec.export_ics213(), mimetype='text/plain',
                     headers={'Content-Disposition': 'attachment; filename=ics213.txt'})

# ── Space Comms (Phase 2c) ───────────────────────────────────────────────────

@private_bp.route('/space/settings', methods=['GET', 'POST'])
def space_settings():
    if request.method == 'POST':
        d = request.json or {}
        sp.set_settings(d.get('station_call', ''), d.get('station_grid', ''))
    return jsonify(sp.get_settings())

@private_bp.route('/space/qso', methods=['GET', 'POST'])
def space_qso():
    if request.method == 'POST':
        d = request.json or {}
        satellite = (d.get('satellite') or '').strip()
        callsign = (d.get('callsign') or '').strip()
        mode = (d.get('mode') or '').strip()
        if not satellite or not callsign or not mode:
            return jsonify(error='Missing satellite, callsign, or mode'), 400
        row = sp.log_qso(satellite, callsign, d.get('their_grid', ''), mode, d.get('notes', ''), 'private')
        socketio.emit('sc_qso', row)
        return jsonify(row)
    return jsonify(qsos=sp.list_qsos())

@private_bp.route('/space/qso/<int:qso_id>', methods=['DELETE'])
def space_qso_delete(qso_id):
    sp.delete_qso(qso_id)
    socketio.emit('sc_qso_deleted', {'id': qso_id})
    return jsonify(ok=True)

@private_bp.route('/space/summary')
def space_summary():
    return jsonify(sp.summary())

@private_bp.route('/space/passes')
def space_passes():
    hours = request.args.get('hours', 48, type=int)
    min_el = request.args.get('min_el', 10.0, type=float)
    return jsonify(passes=sp.next_passes(hours, min_el), satellites=sp.SATELLITES)

@private_bp.route('/space/moon')
def space_moon():
    days = request.args.get('days', 3, type=int)
    min_el = request.args.get('min_el', 10.0, type=float)
    return jsonify(now=sp.moon_now(), windows=sp.moon_windows(days, min_el))

@private_bp.route('/space/tle')
def space_tle_status():
    return jsonify(sp.tle_status())

@private_bp.route('/space/tle/refresh', methods=['POST'])
def space_tle_refresh():
    ok = sp.fetch_tles()
    return jsonify(ok=ok, **sp.tle_status())

@private_bp.route('/space/export/adif')
def space_export_adif():
    return Response(sp.export_adif(), mimetype='text/plain',
                     headers={'Content-Disposition': 'attachment; filename=spacecomms.adi'})

# ── Phase 5: Space Ops (enhanced passes, Doppler, polar plot, Sky Scan API) ──

import space_ops as so

@private_bp.route('/space/ops/passes')
def space_ops_passes():
    hours = request.args.get('hours', 48, type=int)
    sat = request.args.get('sat')
    passes = so.get_passes(hours_ahead=hours, satellite_name=sat)
    return jsonify(passes=passes, tle=so.tle_status())

@private_bp.route('/space/ops/passes/<int:pass_id>')
def space_ops_pass_detail(pass_id):
    detail = so.get_pass_with_doppler(pass_id)
    if not detail:
        return jsonify(error='not found'), 404
    return jsonify(pass_data=detail)

@private_bp.route('/space/ops/polar.svg')
def space_ops_polar():
    hours = request.args.get('hours', 48, type=int)
    passes = so.get_passes(hours_ahead=hours)
    svg = so.polar_plot_svg(passes, size=300)
    return Response(svg, mimetype='image/svg+xml')

@private_bp.route('/space/ops/sats')
def space_ops_sats():
    d = so.db()
    rows = d.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM passes WHERE satellite_name=s.name AND aos > ?) as upcoming "
        "FROM satellites s ORDER BY s.name", (so._now(),)
    ).fetchall()
    sats = []
    for r in rows:
        s = dict(r)
        s['transponders'] = [
            dict(t) for t in d.execute(
                "SELECT * FROM transponders WHERE satellite_name=?", (r['name'],)
            ).fetchall()
        ]
        sats.append(s)
    return jsonify(satellites=sats, tle=so.tle_status())

@private_bp.route('/space/ops/tle/refresh', methods=['POST'])
def space_ops_tle_refresh():
    ok = so.fetch_tles()
    return jsonify(ok=ok, **so.tle_status())

@private_bp.route('/space/ops/skyscan')
def space_ops_skyscan():
    return jsonify(so.skyscan_status())

@private_bp.route('/space/ops/moon')
def space_ops_moon():
    return jsonify(now=so.moon_now(), windows=so.moon_windows())

# ── Phase 5.5: Astronomy Engine ──────────────────────────────────────────────

@private_bp.route('/space/ops/astronomy/planets')
def space_ops_astronomy_planets():
    return jsonify(planets=so.get_planet_positions())

@private_bp.route('/space/ops/astronomy/stars')
def space_ops_astronomy_stars():
    above = request.args.get('above_horizon', '1') != '0'
    return jsonify(stars=so.list_bright_stars(above_horizon_only=above))

@private_bp.route('/space/ops/astronomy/identify')
def space_ops_astronomy_identify():
    try:
        az = float(request.args.get('az', 0))
        el = float(request.args.get('el', 0))
    except (TypeError, ValueError):
        return jsonify(error='az and el required'), 400
    return jsonify(so.identify_celestial(az, el))

@private_bp.route('/space/ops/astronomy/polar.svg')
def space_ops_astronomy_polar():
    svg = so.astronomy_polar_plot_svg(size=300)
    return Response(svg, mimetype='image/svg+xml')

@private_bp.route('/space/ops/astronomy/skyscan')
def space_ops_astronomy_skyscan():
    return jsonify(so.astronomy_skyscan_status())

@private_bp.route('/space/ops/astronomy/planet/<name>/passes')
def space_ops_astronomy_planet_passes(name):
    days = request.args.get('days', 7, type=int)
    return jsonify(so.planet_passes(name, days_ahead=days))

@private_bp.route('/space/ops/astronomy/targets')
def space_ops_astronomy_targets():
    return jsonify(targets=so.celestial_targets())

# ── Phase 5.6: SDR / satdump capture scheduler ───────────────────────────────

@private_bp.route('/space/ops/satdump/schedule', methods=['POST'])
def space_ops_satdump_schedule():
    data = request.json or {}
    pass_id = data.get('pass_id')
    if not pass_id:
        return jsonify(error='pass_id required'), 400
    return jsonify(so.schedule_satdump(pass_id))

@private_bp.route('/space/ops/satdump/jobs')
def space_ops_satdump_jobs():
    return jsonify(jobs=so.list_scheduled_captures())

@private_bp.route('/space/ops/satdump/jobs/<job_id>', methods=['DELETE'])
def space_ops_satdump_cancel(job_id):
    ok = so.cancel_capture(job_id)
    return jsonify(ok=ok)
