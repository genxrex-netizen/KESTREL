import struct, socket, threading, time
import re, subprocess, logging
import requests
from flask import Blueprint, request, jsonify, render_template, Response

import fieldday as fd
from extensions import socketio
from config import MYCALL, KISS_HOST, KISS_PORT, LLM_URL, LLM_MODEL, MESH_PORT

private_bp = Blueprint('private', __name__)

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

_PKT_RE = re.compile(r'^\[0[L.H]\d*\]\s+(.+?)>([^,:]+)[,:](.*)$')

def agw_monitor():
    log = logging.getLogger('agw')
    while True:
        try:
            proc = subprocess.Popen(
                ['journalctl', '-fu', 'direwolf', '--output=cat'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
            log.warning('Direwolf journal tailer started')
            for line in proc.stdout:
                m = _PKT_RE.match(line.strip())
                if m:
                    call_from, call_to, info = m.group(1), m.group(2), m.group(3)
                    socketio.emit('aprs', {
                        'from': call_from,
                        'to':   call_to,
                        'data': info.strip(),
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

def aprs_msg_info(src, dst, msg, num=1):
    return f':{dst.upper()[:9].ljust(9)}:{msg}{{{num:03d}}}'

# ── Routes ────────────────────────────────────────────────────────────────

@private_bp.route('/')
def index():
    return render_template('private/index.html')

@private_bp.route('/send', methods=['POST'])
def send_aprs():
    d = request.json or {}
    dst = d.get('to', '').strip()
    msg = d.get('msg', '').strip()
    if not dst or not msg:
        return jsonify(error='Missing to or msg'), 400
    info  = aprs_msg_info(MYCALL, dst, msg)
    frame = build_ax25_ui(MYCALL, 'APRS', info, via=['WIDE1-1', 'WIDE2-1'])
    kiss_send(frame)
    return jsonify(ok=True)

@private_bp.route('/llm', methods=['POST'])
def llm():
    d = request.json or {}
    prompt = d.get('prompt', '').strip()
    if not prompt:
        return jsonify(error='Missing prompt'), 400
    r = requests.post(LLM_URL, json={
        'model': LLM_MODEL,
        'messages': [{'role': 'user', 'content': prompt}],
        'stream': False,
    }, timeout=120)
    return jsonify(r.json())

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
