from functools import wraps
from flask import session, request, abort

TIERS = ("private", "trusted", "guest")


def current_tier():
    # Private: nginx's auth_basic gates the request before it reaches Flask, then
    # forwards the authenticated user via X-Remote-User (proxy_pass never populates
    # the WSGI REMOTE_USER env var itself — only a server doing its own auth would).
    # gobox-portal strips this header on the guest/trusted vhost so it can't be spoofed.
    if request.headers.get("X-Remote-User"):
        return "private"
    if session.get("trusted_code_valid"):
        return "trusted"
    return "guest"


def require_tier(*allowed):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if current_tier() not in allowed:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco
