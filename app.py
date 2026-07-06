#!/usr/bin/env python3
import struct, socket, threading, time, json
import requests
from flask import Flask, request, jsonify, render_template_string
from flask_socketio import SocketIO

MYCALL      = "KO4KKS-5"
AGW_HOST    = "127.0.0.1"
AGW_PORT    = 8010
KISS_HOST   = "127.0.0.1"
KISS_PORT   = 8001
LLM_URL     = "http://127.0.0.1:8000/v1/chat/completions"
LLM_MODEL   = "qwen2.5-coder:1.5b"
MESH_PORT   = "/dev/ttyACM0"

app = Flask(__name__)
socketio = SocketIO(app, async_mode='threading', cors_allowed_origins='*')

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

import re, subprocess, logging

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

@app.route('/')
def index():
    return render_template_string(HTML)

@app.route('/send', methods=['POST'])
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

@app.route('/llm', methods=['POST'])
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

@app.route('/mesh/send', methods=['POST'])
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

@app.route('/mesh/nodes')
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

@app.route('/callsign/<call>')
def callsign_lookup(call):
    try:
        r = requests.get(f'https://www.hamdb.org/ws/{call.upper()}/json', timeout=10)
        return jsonify(r.json())
    except Exception as e:
        return jsonify(error=str(e)), 500

# ── HTML ──────────────────────────────────────────────────────────────────

HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>KO4KKS Hub</title>
<script src="/static/socket.io.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#0d1117;color:#e6edf3;font-family:monospace;font-size:14px}
header{background:#161b22;border-bottom:1px solid #30363d;padding:10px 16px;display:flex;align-items:center;gap:16px}
header h1{font-size:16px;color:#58a6ff}
nav button{background:none;border:none;color:#8b949e;cursor:pointer;padding:6px 12px;font-family:monospace;font-size:13px;border-bottom:2px solid transparent}
nav button.active{color:#e6edf3;border-color:#58a6ff}
.tab{display:none;padding:16px}
.tab.active{display:block}
.panel{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:12px;margin-bottom:12px}
#aprs-feed{height:360px;overflow-y:auto;font-size:12px;line-height:1.6}
.pkt{border-bottom:1px solid #21262d;padding:3px 0}
.pkt .ts{color:#8b949e;margin-right:8px}
.pkt .call{color:#58a6ff}
.pkt .data{color:#adbac7}
input,textarea{width:100%;background:#0d1117;border:1px solid #30363d;color:#e6edf3;padding:6px 8px;border-radius:4px;font-family:monospace;font-size:13px;margin-top:4px}
label{color:#8b949e;font-size:12px}
button.btn{background:#238636;border:none;color:#fff;padding:6px 14px;border-radius:4px;cursor:pointer;font-family:monospace;margin-top:8px}
button.btn:hover{background:#2ea043}
#llm-out,#cs-out{background:#0d1117;border:1px solid #30363d;border-radius:4px;padding:8px;min-height:80px;white-space:pre-wrap;margin-top:8px;font-size:12px;color:#adbac7}
.row{display:flex;gap:8px}
.row>*{flex:1}
#status-table{width:100%;border-collapse:collapse}
#status-table td,#status-table th{padding:6px 10px;border-bottom:1px solid #21262d;text-align:left}
#status-table th{color:#8b949e;font-weight:normal}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.dot.ok{background:#3fb950}.dot.err{background:#f85149}
</style>
</head>
<body>
<header>
  <h1>KO4KKS Hub</h1>
  <nav>
    <button class="active" onclick="tab('aprs',this)">APRS</button>
    <button onclick="tab('llm',this)">LLM</button>
    <button onclick="tab('callsign',this)">Callsign</button>
    <button onclick="tab('mesh',this)">Mesh</button>
    <button onclick="tab('status',this)">Status</button>
  </nav>
  <span id="agw-status" style="margin-left:auto;font-size:12px;color:#8b949e">● disconnected</span>
</header>

<!-- APRS tab -->
<div id="tab-aprs" class="tab active">
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Live packets</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="document.getElementById('aprs-feed').innerHTML=''">Clear</button>
    </div>
    <div id="aprs-feed"></div>
  </div>
  <div class="panel">
    <div style="color:#8b949e;font-size:12px;margin-bottom:8px">Send APRS message</div>
    <div class="row">
      <div><label>To callsign</label><input id="aprs-to" placeholder="KO4KKS-9"></div>
      <div><label>Message</label><input id="aprs-msg" placeholder="Hello from GoBox"></div>
    </div>
    <button class="btn" onclick="sendAprs()">Transmit</button>
    <span id="aprs-result" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
  </div>
</div>

<!-- LLM tab -->
<div id="tab-llm" class="tab">
  <div class="panel">
    <label>Prompt</label>
    <textarea id="llm-prompt" rows="4" placeholder="Ask anything…"></textarea>
    <button class="btn" onclick="askLlm()">Ask</button>
    <span id="llm-status" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
    <div id="llm-out"></div>
  </div>
</div>

<!-- Callsign tab -->
<div id="tab-callsign" class="tab">
  <div class="panel">
    <label>Callsign</label>
    <div class="row" style="align-items:flex-end">
      <input id="cs-input" placeholder="KO4KKS" style="flex:1">
      <button class="btn" onclick="lookupCall()" style="flex:0;white-space:nowrap;margin-top:0">Lookup</button>
    </div>
    <div id="cs-out"></div>
  </div>
</div>

<!-- Mesh tab -->
<div id="tab-mesh" class="tab">
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Received messages</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="document.getElementById('mesh-feed').innerHTML=''">Clear</button>
    </div>
    <div id="mesh-feed" style="height:240px;overflow-y:auto;font-size:12px;line-height:1.6"></div>
  </div>
  <div class="panel">
    <div style="color:#8b949e;font-size:12px;margin-bottom:8px">Send message</div>
    <div class="row">
      <div><label>To (node ID or blank for broadcast)</label><input id="mesh-to" placeholder="!3a574a09 or leave blank"></div>
      <div><label>Message</label><input id="mesh-msg" placeholder="Hello mesh"></div>
    </div>
    <button class="btn" onclick="sendMesh()">Send</button>
    <span id="mesh-result" style="margin-left:12px;font-size:12px;color:#8b949e"></span>
  </div>
  <div class="panel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
      <span style="color:#8b949e;font-size:12px">Nodes</span>
      <button class="btn" style="background:#21262d;font-size:11px;padding:3px 8px" onclick="loadNodes()">Refresh</button>
    </div>
    <div id="mesh-nodes" style="font-size:12px"></div>
  </div>
</div>

<!-- Status tab -->
<div id="tab-status" class="tab">
  <div class="panel">
    <table id="status-table">
      <tr><th>Service</th><th>Port</th><th>State</th></tr>
      <tr><td>direwolf</td><td>8010 / 8001</td><td id="s-direwolf">…</td></tr>
      <tr><td>aprs-ack</td><td>—</td><td id="s-aprsack">…</td></tr>
      <tr><td>hailo-ollama</td><td>8000</td><td id="s-ollama">…</td></tr>
      <tr><td>openwebui</td><td>8080</td><td id="s-openwebui">…</td></tr>
      <tr><td>kiwix</td><td>8888</td><td id="s-kiwix">…</td></tr>
      <tr><td>calibre</td><td>8083</td><td id="s-calibre">…</td></tr>
      <tr><td>jellyfin</td><td>8096</td><td id="s-jellyfin">…</td></tr>
      <tr><td>nginx</td><td>80 / 443</td><td id="s-nginx">…</td></tr>
    </table>
    <button class="btn" style="margin-top:12px" onclick="checkStatus()">Refresh</button>
  </div>
</div>

<script src="/static/hub.js"></script>
</body>
</html>"""

# ── Service status endpoints ───────────────────────────────────────────────

import subprocess

def svc_active(name):
    r = subprocess.run(['systemctl', 'is-active', name], capture_output=True, text=True)
    return r.stdout.strip() == 'active'

for svc in ('direwolf','aprs-ack','hailo-ollama','openwebui','kiwix','calibre','jellyfin','nginx'):
    def make_route(s):
        @app.route(f'/status/{s}', endpoint=f'status_{s.replace("-","_")}')
        def route():
            return jsonify(active=svc_active(s))
    make_route(svc)

# ── Main ──────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    threading.Thread(target=agw_monitor, daemon=True).start()
    threading.Thread(target=mesh_connect, daemon=True).start()
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
