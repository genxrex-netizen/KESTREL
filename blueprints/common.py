import requests
from flask import Blueprint, jsonify, request, Response, abort

import librarian as lib
from models import get_state

common_bp = Blueprint('common', __name__)


@common_bp.route('/activity/mode')
def activity_mode():
    return jsonify(mode=get_state('mode', 'none'))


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
