import requests
from flask import Blueprint, jsonify, request, Response, abort

import librarian as lib
import connectivity
import sms
import wx_sms
from auth import require_tier
from extensions import socketio
from models import get_state

common_bp = Blueprint('common', __name__)

CALIBRE_URL = "http://127.0.0.1:8083"
JELLYFIN_URL = "http://127.0.0.1:8096"

EXCLUDED_REQ_HEADERS = {"host", "content-length", "connection", "transfer-encoding"}
EXCLUDED_RESP_HEADERS = {"transfer-encoding", "connection", "keep-alive", "content-encoding"}


def _proxy_backend(target_base, subpath):
    target = f"{target_base}/{subpath}"
    if request.query_string:
        target = f"{target}?{request.query_string.decode()}"
    req_headers = {k: v for k, v in request.headers if k.lower() not in EXCLUDED_REQ_HEADERS}
    try:
        resp = requests.request(
            method=request.method, url=target, headers=req_headers,
            data=request.get_data(), timeout=300, allow_redirects=False,
        )
    except requests.exceptions.RequestException:
        abort(502)
    resp_headers = [(k, v) for k, v in resp.headers.items() if k.lower() not in EXCLUDED_RESP_HEADERS]
    if "Location" in resp.headers:
        loc = resp.headers["Location"]
        if loc.startswith(target_base):
            resp_headers = [(k, loc.replace(target_base, "")) if k == "Location" else (k, v) for k, v in resp_headers]
    return Response(resp.content, status=resp.status_code, headers=dict(resp_headers),
                    content_type=resp.headers.get("Content-Type", "application/octet-stream"))


@common_bp.route('/activity/mode')
def activity_mode():
    return jsonify(mode=get_state('mode', 'none'))


@common_bp.route('/api/connectivity')
def api_connectivity():
    return jsonify(connectivity.get_connectivity_status())


# Called by data/gobox-sms-notify.sh (gammu-smsd RunOnReceive hook) over
# 127.0.0.1 only — see data/gammu-smsdrc-staged. No auth: this is a
# loopback-only integration point, same trust boundary as the hook script
# itself running as root under gammu-smsd.
@common_bp.route('/api/sms/inbound', methods=['POST'])
def api_sms_inbound():
    d = request.json or {}
    phone = (d.get('from') or '').strip()
    body = d.get('body') or ''
    if not phone:
        return jsonify(error='Missing from'), 400
    row = sms.create_inbound(phone, body)
    socketio.emit('sms_message', row)
    if sms.is_likely_mms(body):
        reply_row, _err = sms.create_outbound(phone, sms.MMS_AUTOREPLY_TEXT, 'sms-autoreply')
        socketio.emit('sms_message', reply_row)
    product = wx_sms.handle_inbound(phone, body)
    if product:
        socketio.emit('wx_product', product)
    return jsonify(row)


# Called by data/gobox-sms-sent.sh (gammu-smsd RunOnSent hook, see
# data/gammu-smsdrc-staged). Same loopback-only trust boundary as
# /api/sms/inbound above.
@common_bp.route('/api/sms/sent', methods=['POST'])
def api_sms_sent():
    d = request.json or {}
    spool_file = (d.get('file') or '').strip() or None
    phone = (d.get('phone') or '').strip() or None
    row = sms.mark_sent(spool_file=spool_file, phone=phone)
    if row:
        socketio.emit('sms_message', row)
        return jsonify(row)
    return jsonify(error='No matching queued message'), 404


# Same-origin passthrough for Kiwix source tap-through. Mounted at the literal
# /content/<...> path (matching kiwix-serve's own URL scheme exactly) because
# ZIM articles link to their images/CSS/other pages with relative hrefs — proxying
# under any other prefix would break that in-article navigation.
@common_bp.route('/content/<path:subpath>')
def kiwix_content(subpath):
    try:
        r = requests.get(
            f"{lib.KIWIX_URL}/content/{subpath}", params=request.args,
            timeout=10, allow_redirects=False,
        )
    except requests.exceptions.RequestException:
        abort(502)
    headers = {}
    if 'Location' in r.headers:
        headers['Location'] = r.headers['Location'].replace(lib.KIWIX_URL, '')
    return Response(
        r.content, status=r.status_code,
        content_type=r.headers.get('Content-Type', 'application/octet-stream'),
        headers=headers,
    )


@common_bp.route('/books', defaults={'subpath': ''}, methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'])
@common_bp.route('/books/<path:subpath>', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'])
@require_tier('private')
def books_proxy(subpath):
    if request.method == 'OPTIONS':
        resp = Response(status=204)
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, PATCH, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = '*'
        return resp
    return _proxy_backend(CALIBRE_URL, subpath)


@common_bp.route('/media', defaults={'subpath': ''}, methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'])
@common_bp.route('/media/<path:subpath>', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'])
@require_tier('private')
def media_proxy(subpath):
    if request.method == 'OPTIONS':
        resp = Response(status=204)
        resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, PATCH, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = '*'
        return resp
    return _proxy_backend(JELLYFIN_URL, subpath)
